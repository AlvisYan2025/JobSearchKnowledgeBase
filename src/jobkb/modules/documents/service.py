import asyncio
import hashlib
import re
import uuid
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import PurePosixPath

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.adapters.blob import BlobNotFoundError, BlobStore
from jobkb.core.db import new_id, on_commit, on_rollback, utcnow
from jobkb.core.errors import (
    ConflictError,
    NotFoundError,
    NotSupportedError,
    PayloadTooLargeError,
    ServiceUnavailableError,
    UnprocessableError,
)
from jobkb.core.pagination import PageParams
from jobkb.core.security import Principal, Scope
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.documents.extraction import extract_text
from jobkb.modules.documents.models import Document, DocumentKind, DocumentVersion
from jobkb.modules.documents.repository import DocumentRepository
from jobkb.modules.documents.schemas import MAX_TAG_LENGTH, MAX_TAGS, DocumentUpdate

_UNSAFE_FILENAME_CHARS = re.compile(r"[\x00-\x1f\x7f/\\]")
_SAFE_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,10}")


@dataclass(frozen=True)
class Upload:
    filename: str
    content_type: str
    data: bytes

    @cached_property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class DocumentView:
    """A document together with its current version."""

    document: Document
    latest_version: DocumentVersion


def sanitize_filename(filename: str | None) -> str:
    """Keep only the final path component and drop control characters.

    The name is metadata shown back to the user; it is never used as a storage path.
    """
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE_FILENAME_CHARS.sub("", name).strip().strip(".")
    return name[:255] or "upload"


def normalize_tags(tags: Iterable[str]) -> list[str]:
    """Lower-case, trim and de-duplicate, preserving first-seen order."""
    normalized: list[str] = []
    for tag in tags:
        # A single form field may carry several comma-separated tags.
        for part in tag.split(","):
            cleaned = " ".join(part.split()).lower()
            if cleaned and cleaned not in normalized:
                normalized.append(cleaned)
    if len(normalized) > MAX_TAGS:
        raise UnprocessableError(f"A document can have at most {MAX_TAGS} tags.")
    if too_long := [tag for tag in normalized if len(tag) > MAX_TAG_LENGTH]:
        raise UnprocessableError(
            f"Tags can be at most {MAX_TAG_LENGTH} characters: {too_long[0][:20]}..."
        )
    return normalized


class DocumentService:
    def __init__(
        self,
        session: AsyncSession,
        principal: Principal,
        blob_store: BlobStore,
        *,
        max_upload_bytes: int,
        presigned_url_ttl_seconds: int = 300,
    ) -> None:
        self._session = session
        self._principal = principal
        self._blobs = blob_store
        self._max_upload_bytes = max_upload_bytes
        self._presigned_url_ttl = presigned_url_ttl_seconds
        self._repo = DocumentRepository(session)
        self._audit = AuditLog.for_principal(session, principal)

    @property
    def _user_id(self) -> uuid.UUID:
        return self._principal.user_id

    # --- writes ----------------------------------------------------------------

    async def create(
        self,
        *,
        kind: DocumentKind,
        upload: Upload,
        title: str | None = None,
        description: str | None = None,
        tags: Iterable[str] = (),
        is_primary: bool = False,
        notes: str | None = None,
    ) -> DocumentView:
        self._principal.require(Scope.WRITE)
        self._validate_upload(upload)
        filename = sanitize_filename(upload.filename)

        document = Document(
            id=new_id(),
            user_id=self._user_id,
            kind=kind.value,
            title=(title or "").strip() or PurePosixPath(filename).stem or filename,
            description=(description or "").strip() or None,
            tags=normalize_tags(tags),
            is_primary=is_primary,
            latest_version_number=1,
        )
        if is_primary:
            await self._repo.clear_primary(self._user_id, kind.value)
        await self._repo.add(document)
        version = await self._store_version(document, 1, upload, filename, notes)

        self._audit.record(
            "document.create", "document", document.id, kind=document.kind, title=document.title
        )
        return DocumentView(document, version)

    async def add_version(
        self, document_id: uuid.UUID, upload: Upload, *, notes: str | None = None
    ) -> DocumentView:
        self._principal.require(Scope.WRITE)
        self._validate_upload(upload)

        # Lock the document row so two concurrent uploads cannot claim the same number.
        document = await self._get_document(document_id, for_update=True)
        if document.archived_at is not None:
            raise ConflictError(
                "This document is archived. Restore it before adding a version.",
                code="document_archived",
            )
        current = await self._require_version(document, None)
        if current.sha256 == upload.sha256:
            raise ConflictError(
                "This file is identical to the current version, so no new version was created.",
                code="duplicate_content",
                extensions={"version_number": current.version_number},
            )

        number = document.latest_version_number + 1
        version = await self._store_version(
            document, number, upload, sanitize_filename(upload.filename), notes
        )
        document.latest_version_number = number
        document.updated_at = utcnow()
        await self._repo.flush()

        self._audit.record("document.add_version", "document", document.id, version_number=number)
        return DocumentView(document, version)

    async def update(self, document_id: uuid.UUID, patch: DocumentUpdate) -> DocumentView:
        self._principal.require(Scope.WRITE)
        document = await self._get_document(document_id, for_update=True)
        changed = patch.model_fields_set

        if "title" in changed and patch.title is not None:
            document.title = patch.title.strip()
        if "description" in changed:
            document.description = (patch.description or "").strip() or None
        if "tags" in changed and patch.tags is not None:
            document.tags = normalize_tags(patch.tags)

        if "archived" in changed and patch.archived is not None:
            if patch.archived and document.archived_at is None:
                document.archived_at = utcnow()
                document.is_primary = False  # an archived document cannot be the primary
            elif not patch.archived:
                document.archived_at = None

        if "is_primary" in changed and patch.is_primary is not None:
            if patch.is_primary and document.archived_at is not None:
                raise ConflictError(
                    "An archived document cannot be made primary.", code="document_archived"
                )
            if patch.is_primary and not document.is_primary:
                await self._repo.clear_primary(self._user_id, document.kind, except_id=document.id)
            document.is_primary = patch.is_primary

        await self._repo.flush()
        self._audit.record("document.update", "document", document.id, fields=sorted(changed))
        return DocumentView(document, await self._require_version(document, None))

    async def archive(self, document_id: uuid.UUID) -> None:
        """Hide the document. Its versions stay intact for applications that used them."""
        await self.update(document_id, DocumentUpdate(archived=True))

    async def delete_permanently(self, document_id: uuid.UUID) -> None:
        self._principal.require(Scope.WRITE)
        document = await self._get_document(document_id, for_update=True)
        storage_keys = [v.storage_key for v in await self._repo.list_versions(document.id)]

        try:
            await self._repo.delete(document)
        except IntegrityError as exc:
            raise ConflictError(
                "This document was submitted with one or more applications and cannot be "
                "deleted permanently. Archive it instead.",
                code="document_in_use",
            ) from exc

        # Files are removed only once the rows are durably gone. If that step fails
        # the result is an orphaned file, never a document whose file is missing.
        async def remove_blobs() -> None:
            for key in storage_keys:
                await self._blobs.delete(key)

        on_commit(self._session, remove_blobs)
        self._audit.record("document.delete", "document", document_id, versions=len(storage_keys))

    # --- reads -----------------------------------------------------------------

    async def get(self, document_id: uuid.UUID) -> DocumentView:
        self._principal.require(Scope.READ)
        document = await self._get_document(document_id)
        return DocumentView(document, await self._require_version(document, None))

    async def list_documents(
        self,
        params: PageParams,
        *,
        kind: DocumentKind | None = None,
        primary: bool | None = None,
        tag: str | None = None,
        query: str | None = None,
        include_archived: bool = False,
    ) -> tuple[list[DocumentView], str | None]:
        self._principal.require(Scope.READ)
        documents, next_cursor = await self._repo.search(
            self._user_id,
            params,
            kind=kind.value if kind else None,
            primary=primary,
            tag=tag.strip().lower() if tag else None,
            query=query,
            include_archived=include_archived,
        )
        return await self._with_latest_versions(documents), next_cursor

    async def primary_documents(self) -> list[DocumentView]:
        self._principal.require(Scope.READ)
        return await self._with_latest_versions(await self._repo.primary_documents(self._user_id))

    async def list_versions(self, document_id: uuid.UUID) -> list[DocumentVersion]:
        self._principal.require(Scope.READ)
        document = await self._get_document(document_id)
        return await self._repo.list_versions(document.id)

    async def get_text(
        self, document_id: uuid.UUID, version_number: int | None = None
    ) -> DocumentView:
        """The document with the requested version (default: latest), text included."""
        self._principal.require(Scope.READ)
        document = await self._get_document(document_id)
        version = await self._require_version(document, version_number)
        self._audit.record(
            "document.read_text", "document", document.id, version_number=version.version_number
        )
        return DocumentView(document, version)

    async def open_download(
        self, document_id: uuid.UUID, version_number: int | None = None
    ) -> tuple[DocumentVersion, AsyncIterator[bytes]]:
        self._principal.require(Scope.READ)
        document = await self._get_document(document_id)
        version = await self._require_version(document, version_number)
        try:
            stream = await self._blobs.get(version.storage_key)
        except BlobNotFoundError as exc:
            raise ServiceUnavailableError(
                "The file for this document version is missing from storage.",
                code="blob_missing",
            ) from exc
        self._audit.record(
            "document.download", "document", document.id, version_number=version.version_number
        )
        return version, stream

    async def download_url(
        self, document_id: uuid.UUID, version_number: int | None = None
    ) -> tuple[str, int]:
        """A short-lived direct link to the file, where the storage backend supports it."""
        self._principal.require(Scope.READ)
        document = await self._get_document(document_id)
        version = await self._require_version(document, version_number)
        url = await self._blobs.presigned_url(
            version.storage_key, self._presigned_url_ttl, download_filename=version.filename
        )
        if url is None:
            raise NotSupportedError(
                "Direct download links are not available with this storage backend. "
                "Use the /download endpoint instead.",
                code="presigned_urls_unsupported",
            )
        self._audit.record(
            "document.download_url",
            "document",
            document.id,
            version_number=version.version_number,
        )
        return url, self._presigned_url_ttl

    # --- internals -------------------------------------------------------------

    def _validate_upload(self, upload: Upload) -> None:
        if not upload.data:
            raise UnprocessableError("The uploaded file is empty.", code="empty_file")
        if len(upload.data) > self._max_upload_bytes:
            raise PayloadTooLargeError(
                f"The file is larger than the {self._max_upload_bytes} byte limit.",
                extensions={"max_bytes": self._max_upload_bytes},
            )

    async def _store_version(
        self,
        document: Document,
        number: int,
        upload: Upload,
        filename: str,
        notes: str | None,
    ) -> DocumentVersion:
        version_id = new_id()
        extension = PurePosixPath(filename).suffix
        if not _SAFE_EXTENSION.fullmatch(extension):
            extension = ""
        # Keys are built from our own identifiers only, never from user input.
        storage_key = f"users/{self._user_id}/documents/{document.id}/{version_id}{extension}"
        content_type = upload.content_type or "application/octet-stream"

        # Parsing a PDF is CPU-bound, so keep it off the event loop.
        extraction = await asyncio.to_thread(extract_text, upload.data, content_type, filename)

        # The file is written before its row. If the transaction then fails the file
        # is removed again; the reverse order could leave a row pointing at nothing.
        await self._blobs.put(storage_key, upload.data, content_type)

        async def remove_blob() -> None:
            await self._blobs.delete(storage_key)

        on_rollback(self._session, remove_blob)

        version = DocumentVersion(
            id=version_id,
            document_id=document.id,
            user_id=self._user_id,
            version_number=number,
            filename=filename,
            content_type=content_type,
            size_bytes=len(upload.data),
            sha256=upload.sha256,
            storage_key=storage_key,
            extracted_text=extraction.text,
            extraction_status=extraction.status.value,
            notes=(notes or "").strip() or None,
        )
        await self._repo.add(version)
        return version

    async def _get_document(self, document_id: uuid.UUID, *, for_update: bool = False) -> Document:
        document = await self._repo.get(self._user_id, document_id, for_update=for_update)
        if document is None:
            raise NotFoundError(f"Document {document_id} was not found.")
        return document

    async def _require_version(
        self, document: Document, version_number: int | None
    ) -> DocumentVersion:
        number = version_number if version_number is not None else document.latest_version_number
        version = await self._repo.get_version(document.id, number)
        if version is None:
            raise NotFoundError(f"Document {document.id} has no version {number}.")
        return version

    async def _with_latest_versions(self, documents: list[Document]) -> list[DocumentView]:
        versions = await self._repo.latest_versions(documents)
        return [DocumentView(document, versions[document.id]) for document in documents]
