import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from jobkb.adapters.blob import BlobStore
from jobkb.api.deps import IdempotencyDep, PageDep, PrincipalDep, SessionDep, SettingsDep
from jobkb.core.errors import PayloadTooLargeError
from jobkb.core.pagination import Page
from jobkb.modules.documents.models import DocumentKind, ExtractionStatus
from jobkb.modules.documents.schemas import (
    DocumentOut,
    DocumentTextOut,
    DocumentUpdate,
    DocumentVersionOut,
    DownloadUrlOut,
)
from jobkb.modules.documents.service import DocumentService, DocumentView, Upload

router = APIRouter(prefix="/documents", tags=["documents"])

_READ_CHUNK = 1024 * 1024

VersionQuery = Annotated[
    int | None, Query(ge=1, description="Version number. Defaults to the latest version.")
]


def get_blob_store(request: Request) -> BlobStore:
    blob_store: BlobStore = request.app.state.blob_store
    return blob_store


def get_document_service(
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    blob_store: Annotated[BlobStore, Depends(get_blob_store)],
) -> DocumentService:
    return DocumentService(
        session,
        principal,
        blob_store,
        max_upload_bytes=settings.max_upload_bytes,
        presigned_url_ttl_seconds=settings.presigned_url_ttl_seconds,
    )


ServiceDep = Annotated[DocumentService, Depends(get_document_service)]


async def _read_upload(file: UploadFile, max_bytes: int) -> Upload:
    """Read the upload into memory, stopping as soon as it exceeds the limit."""
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(_READ_CHUNK):
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(
                f"The file is larger than the {max_bytes} byte limit.",
                extensions={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return Upload(
        filename=file.filename or "upload",
        content_type=file.content_type or "application/octet-stream",
        data=b"".join(chunks),
    )


def _content_disposition(filename: str) -> str:
    """An attachment header that is safe for any filename (RFC 6266 / RFC 5987)."""
    fallback = filename.encode("ascii", "ignore").decode().replace('"', "_").replace("\\", "_")
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{fallback or 'download'}\"; filename*=UTF-8''{encoded}"


def _to_out(view: DocumentView) -> DocumentOut:
    return DocumentOut.from_parts(view.document, view.latest_version)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentOut,
    summary="Upload a new document",
    description=(
        "Multipart upload. Creates the document and its first version, and extracts "
        "its text when the file is a PDF, DOCX or plain text."
    ),
)
async def create_document(
    service: ServiceDep,
    idempotency: IdempotencyDep,
    settings: SettingsDep,
    file: Annotated[UploadFile, File(description="The document file.")],
    kind: Annotated[DocumentKind, Form()],
    tags: Annotated[
        list[str],
        Form(
            default_factory=list,
            description="Repeat the field, or separate tags with commas.",
        ),
    ],
    title: Annotated[
        str | None, Form(max_length=200, description="Defaults to the file name.")
    ] = None,
    description: Annotated[str | None, Form(max_length=5000)] = None,
    primary: Annotated[
        bool, Form(description="Make this the primary document of its kind.")
    ] = False,
) -> Response:
    upload = await _read_upload(file, settings.max_upload_bytes)

    async def action() -> DocumentOut:
        view = await service.create(
            kind=kind,
            upload=upload,
            title=title,
            description=description,
            tags=tags,
            is_primary=primary,
        )
        return _to_out(view)

    return await idempotency.run(
        payload={
            "kind": kind,
            "title": title,
            "description": description,
            "tags": tags,
            "primary": primary,
            "filename": upload.filename,
            "sha256": upload.sha256,
        },
        status_code=status.HTTP_201_CREATED,
        action=action,
    )


@router.get("", summary="List documents, newest first")
async def list_documents(
    service: ServiceDep,
    page: PageDep,
    kind: Annotated[DocumentKind | None, Query()] = None,
    primary: Annotated[
        bool | None, Query(description="Only primary (true) or only non-primary (false).")
    ] = None,
    tag: Annotated[str | None, Query(description="Only documents carrying this tag.")] = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Search in title and description.")
    ] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> Page[DocumentOut]:
    views, next_cursor = await service.list_documents(
        page, kind=kind, primary=primary, tag=tag, query=q, include_archived=include_archived
    )
    return Page(items=[_to_out(view) for view in views], next_cursor=next_cursor)


@router.get("/{document_id}", summary="Get a document's metadata")
async def get_document(document_id: uuid.UUID, service: ServiceDep) -> DocumentOut:
    return _to_out(await service.get(document_id))


@router.patch("/{document_id}", summary="Update metadata, primary flag or archived state")
async def update_document(
    document_id: uuid.UUID, patch: DocumentUpdate, service: ServiceDep
) -> DocumentOut:
    return _to_out(await service.update(document_id, patch))


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Archive a document, or delete it permanently",
    description=(
        "By default the document is archived: hidden from lists but kept, so past "
        "applications still show what was submitted. `permanent=true` removes the "
        "document and its files for good, and is refused if an application refers to it."
    ),
)
async def delete_document(
    document_id: uuid.UUID,
    service: ServiceDep,
    permanent: Annotated[bool, Query()] = False,
) -> Response:
    if permanent:
        await service.delete_permanently(document_id)
    else:
        await service.archive(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{document_id}/versions",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentOut,
    summary="Upload a new version of a document",
    description="Earlier versions are kept unchanged and stay downloadable.",
)
async def add_document_version(
    document_id: uuid.UUID,
    service: ServiceDep,
    idempotency: IdempotencyDep,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    notes: Annotated[
        str | None, Form(max_length=2000, description="What changed in this version.")
    ] = None,
) -> Response:
    upload = await _read_upload(file, settings.max_upload_bytes)

    async def action() -> DocumentOut:
        return _to_out(await service.add_version(document_id, upload, notes=notes))

    return await idempotency.run(
        payload={"filename": upload.filename, "sha256": upload.sha256, "notes": notes},
        status_code=status.HTTP_201_CREATED,
        action=action,
    )


@router.get("/{document_id}/versions", summary="List a document's versions, newest first")
async def list_document_versions(
    document_id: uuid.UUID, service: ServiceDep
) -> list[DocumentVersionOut]:
    versions = await service.list_versions(document_id)
    return [DocumentVersionOut.model_validate(version) for version in versions]


@router.get(
    "/{document_id}/text",
    summary="Get a document's content as plain text",
    description="The text extracted at upload time. This is what agents should read.",
)
async def get_document_text(
    document_id: uuid.UUID, service: ServiceDep, version: VersionQuery = None
) -> DocumentTextOut:
    view = await service.get_text(document_id, version)
    text = view.latest_version.extracted_text
    return DocumentTextOut(
        document_id=view.document.id,
        version_id=view.latest_version.id,
        version_number=view.latest_version.version_number,
        kind=DocumentKind(view.document.kind),
        title=view.document.title,
        filename=view.latest_version.filename,
        extraction_status=ExtractionStatus(view.latest_version.extraction_status),
        text=text,
        char_count=len(text or ""),
    )


@router.get(
    "/{document_id}/download",
    summary="Download the original file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def download_document(
    document_id: uuid.UUID, service: ServiceDep, version: VersionQuery = None
) -> StreamingResponse:
    document_version, stream = await service.open_download(document_id, version)
    return StreamingResponse(
        stream,
        media_type=document_version.content_type,
        headers={
            "Content-Length": str(document_version.size_bytes),
            "Content-Disposition": _content_disposition(document_version.filename),
            "ETag": f'"{document_version.sha256}"',
            # Uploaded content is served as a download and never interpreted by a browser.
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/{document_id}/download-url",
    summary="Get a short-lived direct download link",
    description=(
        "Returns a presigned URL so a client can fetch the file straight from object "
        "storage. Answers 501 when the storage backend has no such links."
    ),
)
async def get_document_download_url(
    document_id: uuid.UUID, service: ServiceDep, version: VersionQuery = None
) -> DownloadUrlOut:
    url, expires_in = await service.download_url(document_id, version)
    return DownloadUrlOut(url=url, expires_in=expires_in)
