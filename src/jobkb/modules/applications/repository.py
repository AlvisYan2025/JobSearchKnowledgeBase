import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.pagination import PageParams, created_at_key, id_key, paginate
from jobkb.modules.applications.models import (
    CLOSED_STATUSES,
    Application,
    ApplicationAssessment,
    ApplicationDocument,
    ApplicationEvent,
    EventType,
)
from jobkb.modules.documents.models import Document, DocumentVersion
from jobkb.modules.documents.repository import escape_like

_CLOSED = tuple(status.value for status in CLOSED_STATUSES)


class ApplicationRepository:
    """Every query is filtered by ``user_id``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- applications ----------------------------------------------------------

    async def get(
        self, user_id: uuid.UUID, application_id: uuid.UUID, *, for_update: bool = False
    ) -> Application | None:
        statement = select(Application).where(
            Application.id == application_id, Application.user_id == user_id
        )
        if for_update:
            statement = statement.with_for_update()
        result: Application | None = await self._session.scalar(statement)
        return result

    async def search(
        self,
        user_id: uuid.UUID,
        params: PageParams,
        *,
        statuses: Sequence[str] = (),
        company: str | None = None,
        query: str | None = None,
        applied_from: datetime | None = None,
        applied_to: datetime | None = None,
    ) -> tuple[list[Application], str | None]:
        statement = select(Application).where(Application.user_id == user_id)
        if statuses:
            statement = statement.where(Application.status.in_(statuses))
        if company:
            statement = statement.where(
                Application.company.ilike(f"%{escape_like(company)}%", escape="\\")
            )
        if query:
            pattern = f"%{escape_like(query)}%"
            statement = statement.where(
                or_(
                    Application.company.ilike(pattern, escape="\\"),
                    Application.role_title.ilike(pattern, escape="\\"),
                    Application.location.ilike(pattern, escape="\\"),
                    Application.notes.ilike(pattern, escape="\\"),
                    Application.job_description.ilike(pattern, escape="\\"),
                )
            )
        if applied_from is not None:
            statement = statement.where(Application.applied_at >= applied_from)
        if applied_to is not None:
            statement = statement.where(Application.applied_at <= applied_to)
        return await paginate(
            self._session,
            statement,
            keys=[created_at_key(Application.created_at), id_key(Application.id)],
            params=params,
        )

    async def find_open_duplicate(
        self, user_id: uuid.UUID, company: str, role_title: str, closed_statuses: Sequence[str]
    ) -> Application | None:
        result: Application | None = await self._session.scalar(
            select(Application)
            .where(
                Application.user_id == user_id,
                func.lower(Application.company) == company.lower(),
                func.lower(Application.role_title) == role_title.lower(),
                Application.status.not_in(closed_statuses),
            )
            .order_by(Application.created_at.desc())
            .limit(1)
        )
        return result

    async def count_by_status(self, user_id: uuid.UUID) -> dict[str, int]:
        result = await self._session.execute(
            select(Application.status, func.count().label("total"))
            .where(Application.user_id == user_id)
            .group_by(Application.status)
        )
        return {row.status: row.total for row in result.all()}

    async def add(self, entity: Application | ApplicationEvent) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()

    async def delete(self, application: Application) -> None:
        await self._session.execute(delete(Application).where(Application.id == application.id))
        self._session.expunge(application)

    # --- events ----------------------------------------------------------------

    async def list_events(self, application_id: uuid.UUID) -> list[ApplicationEvent]:
        result = await self._session.scalars(
            select(ApplicationEvent)
            .where(ApplicationEvent.application_id == application_id)
            .order_by(ApplicationEvent.occurred_at.desc(), ApplicationEvent.id.desc())
        )
        return list(result.all())

    # --- linked documents ------------------------------------------------------

    async def link_document(
        self, user_id: uuid.UUID, application_id: uuid.UUID, version: DocumentVersion
    ) -> None:
        """Link a version, replacing any other version of the same document."""
        statement = insert(ApplicationDocument).values(
            application_id=application_id,
            document_id=version.document_id,
            document_version_id=version.id,
            user_id=user_id,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["application_id", "document_id"],
                set_={"document_version_id": statement.excluded.document_version_id},
            )
        )

    async def unlink_document(self, application_id: uuid.UUID, document_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(ApplicationDocument)
            .where(
                ApplicationDocument.application_id == application_id,
                ApplicationDocument.document_id == document_id,
            )
            .returning(ApplicationDocument.document_id)
        )
        return result.first() is not None

    async def linked_documents(
        self, application_id: uuid.UUID
    ) -> list[tuple[Document, DocumentVersion]]:
        result = await self._session.execute(
            select(Document, DocumentVersion)
            .join(ApplicationDocument, ApplicationDocument.document_id == Document.id)
            .join(
                DocumentVersion,
                DocumentVersion.id == ApplicationDocument.document_version_id,
            )
            .where(ApplicationDocument.application_id == application_id)
            .order_by(Document.kind, Document.title)
        )
        return [(document, version) for document, version in result.all()]

    # --- assessment ------------------------------------------------------------

    async def get_assessment(
        self, user_id: uuid.UUID, application_id: uuid.UUID, *, for_update: bool = False
    ) -> ApplicationAssessment | None:
        statement = select(ApplicationAssessment).where(
            ApplicationAssessment.application_id == application_id,
            ApplicationAssessment.user_id == user_id,
        )
        if for_update:
            statement = statement.with_for_update()
        result: ApplicationAssessment | None = await self._session.scalar(statement)
        return result

    async def add_assessment(self, assessment: ApplicationAssessment) -> None:
        self._session.add(assessment)
        await self._session.flush()

    async def delete_assessment(self, assessment: ApplicationAssessment) -> None:
        await self._session.delete(assessment)
        await self._session.flush()

    async def open_follow_ups(
        self, user_id: uuid.UUID, *, start: datetime, end: datetime
    ) -> list[tuple[Application, ApplicationEvent]]:
        """Follow-ups on applications that are still open, soonest first."""
        result = await self._session.execute(
            select(Application, ApplicationEvent)
            .join(ApplicationEvent, ApplicationEvent.application_id == Application.id)
            .where(
                Application.user_id == user_id,
                Application.status.notin_(_CLOSED),
                ApplicationEvent.user_id == user_id,
                ApplicationEvent.type == EventType.FOLLOW_UP.value,
                ApplicationEvent.occurred_at >= start,
                ApplicationEvent.occurred_at < end,
            )
            .order_by(ApplicationEvent.occurred_at, ApplicationEvent.id)
        )
        return [(application, event) for application, event in result.all()]

    async def open_assessments(
        self, user_id: uuid.UUID
    ) -> list[tuple[Application, ApplicationAssessment]]:
        result = await self._session.execute(
            select(Application, ApplicationAssessment)
            .join(
                ApplicationAssessment,
                ApplicationAssessment.application_id == Application.id,
            )
            .where(
                Application.user_id == user_id,
                Application.status.notin_(_CLOSED),
                ApplicationAssessment.user_id == user_id,
            )
            .order_by(Application.company, Application.id)
        )
        return [(application, assessment) for application, assessment in result.all()]
