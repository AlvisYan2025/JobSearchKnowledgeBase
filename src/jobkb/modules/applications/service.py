import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.db import utcnow
from jobkb.core.errors import ConflictError, NotFoundError, UnprocessableError
from jobkb.core.pagination import PageParams
from jobkb.core.security import Principal, Scope
from jobkb.modules.applications.models import (
    CLOSED_STATUSES,
    Application,
    ApplicationAssessment,
    ApplicationEvent,
    ApplicationStatus,
    EventType,
)
from jobkb.modules.applications.repository import ApplicationRepository
from jobkb.modules.applications.schemas import (
    ApplicationCreate,
    ApplicationUpdate,
    AssessmentUpdate,
    DocumentRef,
    EventCreate,
    HiringStep,
    StepStatus,
)
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.documents.models import Document, DocumentVersion
from jobkb.modules.documents.repository import DocumentRepository

_CLOSED = sorted(status.value for status in CLOSED_STATUSES)
# Columns a PATCH may set to null. Company and role title are required.
_NULLABLE_FIELDS = (
    "location",
    "work_mode",
    "employment_type",
    "posting_url",
    "source",
    "external_id",
    "job_description",
    "applied_at",
    "notes",
)


@dataclass(frozen=True)
class ApplicationDetail:
    application: Application
    events: list[ApplicationEvent]  # newest first
    documents: list[tuple[Document, DocumentVersion]]
    assessment: ApplicationAssessment | None


# How far ahead the home page looks for follow-ups. Hiring steps have no date:
# upcoming and scheduled ones are included whenever the application is still open.
UPCOMING_DAYS = 7
_UPCOMING_LIMIT = 20
_OPEN_STEP = {StepStatus.UPCOMING, StepStatus.SCHEDULED}


@dataclass(frozen=True)
class UpcomingItem:
    """One thing still ahead on an open application."""

    application_id: uuid.UUID
    company: str
    role_title: str
    title: str
    when: datetime | None
    status: str | None


@dataclass(frozen=True)
class ApplicationStats:
    total: int
    open: int
    by_status: dict[ApplicationStatus, int]


class ApplicationService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self._principal = principal
        self._repo = ApplicationRepository(session)
        self._documents = DocumentRepository(session)
        self._audit = AuditLog.for_principal(session, principal)

    @property
    def _user_id(self) -> uuid.UUID:
        return self._principal.user_id

    # --- writes ----------------------------------------------------------------

    async def create(self, payload: ApplicationCreate) -> ApplicationDetail:
        self._principal.require(Scope.WRITE)

        if not payload.allow_duplicate:
            existing = await self._repo.find_open_duplicate(
                self._user_id, payload.company, payload.role_title, _CLOSED
            )
            if existing is not None:
                raise ConflictError(
                    f"There is already an open application for {existing.role_title} at "
                    f"{existing.company}. Add to it, or send allow_duplicate=true to "
                    "record another one.",
                    code="duplicate_application",
                    extensions={"existing_application_id": str(existing.id)},
                )

        # Resolve documents before writing anything, so a bad reference changes nothing.
        versions = await self._resolve_documents(payload.documents)

        now = utcnow()
        applied_at = payload.applied_at
        if applied_at is None and payload.status is not ApplicationStatus.SAVED:
            applied_at = now
        recorded_at = applied_at or now

        application = Application(
            user_id=self._user_id,
            company=payload.company,
            role_title=payload.role_title,
            location=payload.location,
            work_mode=payload.work_mode.value if payload.work_mode else None,
            employment_type=payload.employment_type,
            posting_url=payload.posting_url,
            source=payload.source,
            external_id=payload.external_id,
            job_description=payload.job_description,
            status=payload.status.value,
            status_changed_at=recorded_at,
            applied_at=applied_at,
            notes=payload.notes,
            extra=payload.extra,
        )
        await self._repo.add(application)
        await self._repo.add(
            ApplicationEvent(
                application_id=application.id,
                user_id=self._user_id,
                type=EventType.STATUS_CHANGE.value,
                occurred_at=recorded_at,
                title="Application recorded",
                to_status=payload.status.value,
            )
        )
        for version in versions:
            await self._repo.link_document(self._user_id, application.id, version)

        self._audit.record(
            "application.create",
            "application",
            application.id,
            company=application.company,
            role_title=application.role_title,
            status=application.status,
        )
        return await self._detail(application)

    async def update(
        self, application_id: uuid.UUID, patch: ApplicationUpdate
    ) -> ApplicationDetail:
        self._principal.require(Scope.WRITE)
        application = await self._get(application_id, for_update=True)
        changed = patch.model_fields_set

        if "company" in changed and patch.company is not None:
            application.company = patch.company
        if "role_title" in changed and patch.role_title is not None:
            application.role_title = patch.role_title
        for field in _NULLABLE_FIELDS:
            if field in changed:
                value = getattr(patch, field)
                setattr(application, field, getattr(value, "value", value))
        if "extra" in changed:
            application.extra = patch.extra or {}

        await self._repo.flush()
        self._audit.record(
            "application.update", "application", application.id, fields=sorted(changed)
        )
        return await self._detail(application)

    async def delete(self, application_id: uuid.UUID) -> None:
        self._principal.require(Scope.WRITE)
        application = await self._get(application_id, for_update=True)
        await self._repo.delete(application)
        self._audit.record(
            "application.delete",
            "application",
            application_id,
            company=application.company,
            role_title=application.role_title,
        )

    async def add_event(self, application_id: uuid.UUID, payload: EventCreate) -> ApplicationDetail:
        """Append to the timeline. A status_change event also moves the application."""
        self._principal.require(Scope.WRITE)
        # Locked so that two concurrent status changes are applied one after the other.
        application = await self._get(application_id, for_update=True)
        occurred_at = payload.occurred_at or utcnow()

        from_status: str | None = None
        to_status: str | None = None
        if payload.type is EventType.STATUS_CHANGE and payload.status is not None:
            current = ApplicationStatus(application.status)
            if payload.status is current:
                raise ConflictError(
                    f"The application is already '{current.value}'.", code="status_unchanged"
                )
            if current in CLOSED_STATUSES and not payload.reopen:
                raise ConflictError(
                    f"The application is closed ('{current.value}'). "
                    "Send reopen=true to change its status.",
                    code="application_closed",
                )
            from_status, to_status = current.value, payload.status.value
            application.status = to_status
            application.status_changed_at = occurred_at
            if application.applied_at is None and payload.status is not ApplicationStatus.SAVED:
                application.applied_at = occurred_at

        await self._repo.add(
            ApplicationEvent(
                application_id=application.id,
                user_id=self._user_id,
                type=payload.type.value,
                occurred_at=occurred_at,
                title=payload.title,
                body=payload.body,
                from_status=from_status,
                to_status=to_status,
                data=payload.data,
            )
        )
        # Any activity counts as a change to the application.
        application.updated_at = utcnow()
        await self._repo.flush()

        self._audit.record(
            "application.add_event",
            "application",
            application.id,
            type=payload.type.value,
            to_status=to_status,
        )
        return await self._detail(application)

    async def link_document(self, application_id: uuid.UUID, ref: DocumentRef) -> ApplicationDetail:
        self._principal.require(Scope.WRITE)
        application = await self._get(application_id, for_update=True)
        (version,) = await self._resolve_documents([ref])
        await self._repo.link_document(self._user_id, application.id, version)
        self._audit.record(
            "application.link_document",
            "application",
            application.id,
            document_id=str(version.document_id),
            version_number=version.version_number,
        )
        return await self._detail(application)

    async def unlink_document(self, application_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self._principal.require(Scope.WRITE)
        application = await self._get(application_id, for_update=True)
        if not await self._repo.unlink_document(application.id, document_id):
            raise NotFoundError(f"Document {document_id} is not linked to this application.")
        self._audit.record(
            "application.unlink_document",
            "application",
            application.id,
            document_id=str(document_id),
        )

    async def save_assessment(
        self, application_id: uuid.UUID, patch: AssessmentUpdate
    ) -> ApplicationDetail:
        """Update only the fields the caller sent. A list, when sent, replaces that list."""
        self._principal.require(Scope.WRITE)
        changed = patch.model_fields_set
        if not changed:
            raise UnprocessableError("Send at least one field to update.", code="empty_update")

        # Lock the application so two saves cannot each try to insert the first row.
        application = await self._get(application_id, for_update=True)
        row = await self._repo.get_assessment(self._user_id, application.id, for_update=True)
        if row is None:
            row = ApplicationAssessment(
                application_id=application.id,
                user_id=self._user_id,
                hiring_steps=[],
                preparation=[],
                additional={},
            )
            await self._repo.add_assessment(row)

        if "match_score" in changed:
            row.match_score = patch.match_score
        if "match_summary" in changed:
            row.match_summary = patch.match_summary
        if "hiring_steps" in changed:
            row.hiring_steps = _dump_items(patch.hiring_steps)
        if "preparation" in changed:
            row.preparation = _dump_items(patch.preparation)
        if "additional" in changed:
            row.additional = patch.additional or {}

        await self._repo.flush()
        self._audit.record(
            "application.assessment.update",
            "application",
            application.id,
            fields=sorted(changed),
        )
        return await self._detail(application)

    async def clear_assessment(self, application_id: uuid.UUID) -> None:
        self._principal.require(Scope.WRITE)
        application = await self._get(application_id, for_update=True)
        row = await self._repo.get_assessment(self._user_id, application.id, for_update=True)
        if row is None:
            return
        await self._repo.delete_assessment(row)
        self._audit.record("application.assessment.clear", "application", application.id)

    # --- reads -----------------------------------------------------------------

    async def get(self, application_id: uuid.UUID) -> ApplicationDetail:
        self._principal.require(Scope.READ)
        application = await self._get(application_id)
        self._audit.record("application.read", "application", application.id)
        return await self._detail(application)

    async def list_applications(
        self,
        params: PageParams,
        *,
        statuses: Sequence[ApplicationStatus] = (),
        open_only: bool = False,
        company: str | None = None,
        query: str | None = None,
        applied_from: datetime | None = None,
        applied_to: datetime | None = None,
    ) -> tuple[list[Application], str | None]:
        self._principal.require(Scope.READ)
        wanted = {status.value for status in statuses}
        if open_only:
            open_statuses = {status.value for status in ApplicationStatus} - set(_CLOSED)
            wanted = wanted & open_statuses if wanted else open_statuses
            if not wanted:  # e.g. status=rejected together with open=true
                return [], None
        return await self._repo.search(
            self._user_id,
            params,
            statuses=sorted(wanted),
            company=company,
            query=query,
            applied_from=applied_from,
            applied_to=applied_to,
        )

    async def upcoming(self) -> list[UpcomingItem]:
        """Hiring steps still ahead, and follow-ups in the next ``UPCOMING_DAYS`` days."""
        self._principal.require(Scope.READ)
        start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=UPCOMING_DAYS)
        items = [
            UpcomingItem(
                application_id=application.id,
                company=application.company,
                role_title=application.role_title,
                title=event.title or "Follow up",
                when=event.occurred_at,
                status=None,
            )
            for application, event in await self._repo.open_follow_ups(
                self._user_id, start=start, end=end
            )
        ]
        steps: list[tuple[str, str, UpcomingItem]] = []
        for application, assessment in await self._repo.open_assessments(self._user_id):
            for raw in assessment.hiring_steps:
                step = _open_step(raw)
                if step is None:
                    continue
                steps.append(
                    (
                        application.company.casefold(),
                        step.name.casefold(),
                        UpcomingItem(
                            application_id=application.id,
                            company=application.company,
                            role_title=application.role_title,
                            title=step.name,
                            when=None,
                            status=step.status.value,
                        ),
                    )
                )
        steps.sort(
            key=lambda item: (
                0 if item[2].status == StepStatus.SCHEDULED.value else 1,
                item[0],
                item[1],
            )
        )
        return (items + [item for _, _, item in steps])[:_UPCOMING_LIMIT]

    async def stats(self) -> ApplicationStats:
        self._principal.require(Scope.READ)
        counts = await self._repo.count_by_status(self._user_id)
        by_status = {status: counts.get(status.value, 0) for status in ApplicationStatus}
        return ApplicationStats(
            total=sum(by_status.values()),
            open=sum(n for status, n in by_status.items() if status not in CLOSED_STATUSES),
            by_status=by_status,
        )

    # --- internals -------------------------------------------------------------

    async def _get(self, application_id: uuid.UUID, *, for_update: bool = False) -> Application:
        application = await self._repo.get(self._user_id, application_id, for_update=for_update)
        if application is None:
            raise NotFoundError(f"Application {application_id} was not found.")
        return application

    async def _detail(self, application: Application) -> ApplicationDetail:
        return ApplicationDetail(
            application=application,
            events=await self._repo.list_events(application.id),
            documents=await self._repo.linked_documents(application.id),
            assessment=await self._repo.get_assessment(self._user_id, application.id),
        )

    async def _resolve_documents(self, refs: Sequence[DocumentRef]) -> list[DocumentVersion]:
        """Turn references into the caller's own document versions, pinning 'latest'."""
        seen: set[uuid.UUID] = set()
        versions: list[DocumentVersion] = []
        for ref in refs:
            if ref.document_id in seen:
                raise UnprocessableError(
                    f"Document {ref.document_id} is listed more than once.",
                    code="duplicate_document",
                )
            seen.add(ref.document_id)

            document = await self._documents.get(self._user_id, ref.document_id)
            if document is None:
                raise UnprocessableError(
                    f"Document {ref.document_id} was not found.", code="unknown_document"
                )
            number = ref.version_number or document.latest_version_number
            version = await self._documents.get_version(document.id, number)
            if version is None:
                raise UnprocessableError(
                    f"Document {ref.document_id} has no version {number}.",
                    code="unknown_document_version",
                )
            versions.append(version)
        return versions


def _open_step(raw: object) -> HiringStep | None:
    try:
        step = HiringStep.model_validate(raw)
    except ValidationError:
        return None
    if step.status not in _OPEN_STEP:
        return None
    return step


def _dump_items(items: Sequence[BaseModel] | None) -> list[dict[str, Any]]:
    if not items:
        return []
    return [item.model_dump(mode="json", exclude_none=True) for item in items]
