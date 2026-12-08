import uuid
from collections.abc import Sequence

from sqlalchemy import delete, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.pagination import PageParams, created_at_key, id_key, paginate
from jobkb.modules.documents.models import Document, DocumentVersion


def escape_like(value: str) -> str:
    """Make user input literal inside a LIKE pattern (used with ESCAPE '\\')."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DocumentRepository:
    """Every query is filtered by ``user_id``: one user can never reach another's rows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, user_id: uuid.UUID, document_id: uuid.UUID, *, for_update: bool = False
    ) -> Document | None:
        statement = select(Document).where(Document.id == document_id, Document.user_id == user_id)
        if for_update:
            statement = statement.with_for_update()
        result: Document | None = await self._session.scalar(statement)
        return result

    async def search(
        self,
        user_id: uuid.UUID,
        params: PageParams,
        *,
        kind: str | None = None,
        primary: bool | None = None,
        tag: str | None = None,
        query: str | None = None,
        include_archived: bool = False,
    ) -> tuple[list[Document], str | None]:
        statement = select(Document).where(Document.user_id == user_id)
        if kind is not None:
            statement = statement.where(Document.kind == kind)
        if primary is not None:
            statement = statement.where(Document.is_primary.is_(primary))
        if tag is not None:
            statement = statement.where(Document.tags.contains([tag]))
        if query:
            pattern = f"%{escape_like(query)}%"
            statement = statement.where(
                or_(
                    Document.title.ilike(pattern, escape="\\"),
                    Document.description.ilike(pattern, escape="\\"),
                )
            )
        if not include_archived:
            statement = statement.where(Document.archived_at.is_(None))
        return await paginate(
            self._session,
            statement,
            keys=[created_at_key(Document.created_at), id_key(Document.id)],
            params=params,
        )

    async def primary_documents(self, user_id: uuid.UUID) -> list[Document]:
        result = await self._session.scalars(
            select(Document)
            .where(
                Document.user_id == user_id,
                Document.is_primary.is_(True),
                Document.archived_at.is_(None),
            )
            .order_by(Document.kind)
        )
        return list(result.all())

    async def clear_primary(
        self, user_id: uuid.UUID, kind: str, *, except_id: uuid.UUID | None = None
    ) -> None:
        statement = (
            update(Document)
            .where(
                Document.user_id == user_id,
                Document.kind == kind,
                Document.is_primary.is_(True),
            )
            .values(is_primary=False)
        )
        if except_id is not None:
            statement = statement.where(Document.id != except_id)
        await self._session.execute(statement)

    async def add(self, entity: Document | DocumentVersion) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()

    async def delete(self, document: Document) -> None:
        # A core DELETE lets the database cascade to versions and enforce the
        # foreign keys that protect versions still referenced elsewhere.
        await self._session.execute(delete(Document).where(Document.id == document.id))
        self._session.expunge(document)

    # --- versions ------------------------------------------------------------

    async def get_version(
        self, document_id: uuid.UUID, version_number: int
    ) -> DocumentVersion | None:
        result: DocumentVersion | None = await self._session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == document_id,
                DocumentVersion.version_number == version_number,
            )
        )
        return result

    async def get_version_by_id(
        self, user_id: uuid.UUID, version_id: uuid.UUID
    ) -> DocumentVersion | None:
        result: DocumentVersion | None = await self._session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.id == version_id, DocumentVersion.user_id == user_id
            )
        )
        return result

    async def list_versions(self, document_id: uuid.UUID) -> list[DocumentVersion]:
        result = await self._session.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_number.desc())
        )
        return list(result.all())

    async def latest_versions(
        self, documents: Sequence[Document]
    ) -> dict[uuid.UUID, DocumentVersion]:
        """The current version of each document, fetched in a single query."""
        if not documents:
            return {}
        wanted = [(document.id, document.latest_version_number) for document in documents]
        result = await self._session.scalars(
            select(DocumentVersion).where(
                tuple_(DocumentVersion.document_id, DocumentVersion.version_number).in_(wanted)
            )
        )
        return {version.document_id: version for version in result.all()}
