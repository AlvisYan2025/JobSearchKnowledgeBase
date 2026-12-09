import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from jobkb.modules.applications.models import (
    Application,
    ApplicationEvent,
    ApplicationStatus,
    EventType,
    WorkMode,
)
from jobkb.modules.documents.models import Document, DocumentKind, DocumentVersion

MAX_EXTRA_BYTES = 16 * 1024
MAX_JOB_DESCRIPTION_CHARS = 100_000


def _assume_utc(value: datetime) -> datetime:
    """Accept dates and naive timestamps from agents, reading them as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _limit_extra(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if len(json.dumps(value).encode()) > MAX_EXTRA_BYTES:
        raise ValueError(f"must serialise to at most {MAX_EXTRA_BYTES} bytes")
    return value


Timestamp = Annotated[datetime, AfterValidator(_assume_utc)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Url = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^https?://\S+$")
]
Extra = Annotated[dict[str, JsonValue], AfterValidator(_limit_extra)]


class DocumentRef(BaseModel):
    """Points at a document version. Without a version number, the current one is used
    and pinned, so later edits to the document do not change what was submitted."""

    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID
    version_number: Annotated[int | None, Field(ge=1)] = None


class ApplicationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: ShortText
    role_title: ShortText
    location: ShortText | None = None
    work_mode: WorkMode | None = None
    employment_type: Annotated[
        str | None, Field(max_length=50, examples=["full_time", "contract"])
    ] = None
    posting_url: Url | None = None
    source: Annotated[
        str | None, Field(max_length=100, examples=["linkedin", "referral", "company_site"])
    ] = None
    external_id: Annotated[
        str | None, Field(max_length=200, description="The employer's job or requisition ID.")
    ] = None
    job_description: Annotated[
        str | None,
        Field(
            max_length=MAX_JOB_DESCRIPTION_CHARS,
            description="A snapshot of the posting, kept because postings get taken down.",
        ),
    ] = None
    status: ApplicationStatus = ApplicationStatus.APPLIED
    applied_at: Annotated[
        Timestamp | None,
        Field(description="Defaults to now when the status is beyond 'saved'."),
    ] = None
    notes: Annotated[str | None, Field(max_length=20_000)] = None
    extra: Extra = Field(
        default_factory=dict,
        description="Free-form details, e.g. salary range, referrer, recruiter.",
    )
    documents: list[DocumentRef] = Field(
        default_factory=list,
        max_length=20,
        description="The documents submitted with this application.",
    )
    allow_duplicate: Annotated[
        bool,
        Field(
            description=(
                "By default, recording an application is refused when an open one for the "
                "same company and role already exists. Set to true to record it anyway."
            )
        ),
    ] = False


class ApplicationUpdate(BaseModel):
    """Only the fields that are sent are changed. Status changes go through events."""

    model_config = ConfigDict(extra="forbid")

    company: ShortText | None = None
    role_title: ShortText | None = None
    location: ShortText | None = None
    work_mode: WorkMode | None = None
    employment_type: Annotated[str | None, Field(max_length=50)] = None
    posting_url: Url | None = None
    source: Annotated[str | None, Field(max_length=100)] = None
    external_id: Annotated[str | None, Field(max_length=200)] = None
    job_description: Annotated[str | None, Field(max_length=MAX_JOB_DESCRIPTION_CHARS)] = None
    applied_at: Timestamp | None = None
    notes: Annotated[str | None, Field(max_length=20_000)] = None
    extra: Extra | None = None

    @model_validator(mode="after")
    def _required_fields_stay_set(self) -> Self:
        for field in ("company", "role_title"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"'{field}' cannot be cleared")
        return self


class EventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: EventType
    status: Annotated[
        ApplicationStatus | None,
        Field(description="The new status. Required for, and only allowed with, status_change."),
    ] = None
    reopen: Annotated[
        bool,
        Field(
            description=(
                "Must be true to move an application out of a closed status "
                "(accepted, rejected, withdrawn)."
            )
        ),
    ] = False
    occurred_at: Annotated[
        Timestamp | None,
        Field(description="When it happened or is scheduled. Defaults to now."),
    ] = None
    title: Annotated[str | None, Field(max_length=200, examples=["Technical phone screen"])] = None
    body: Annotated[str | None, Field(max_length=20_000)] = None
    data: Annotated[
        Extra | None,
        Field(description="Structured details, e.g. interviewer names or a meeting link."),
    ] = None

    @model_validator(mode="after")
    def _status_only_with_status_change(self) -> Self:
        if self.type is EventType.STATUS_CHANGE and self.status is None:
            raise ValueError("a status_change event needs 'status'")
        if self.type is not EventType.STATUS_CHANGE and self.status is not None:
            raise ValueError("'status' is only allowed on status_change events")
        if self.type is not EventType.STATUS_CHANGE and not (self.title or self.body):
            raise ValueError("give the event a 'title' or a 'body'")
        return self


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: EventType
    occurred_at: datetime
    title: str | None
    body: str | None
    from_status: ApplicationStatus | None
    to_status: ApplicationStatus | None
    data: dict[str, JsonValue] | None
    created_at: datetime


class LinkedDocumentOut(BaseModel):
    document_id: uuid.UUID
    kind: DocumentKind
    title: str
    version_id: uuid.UUID
    version_number: int
    filename: str
    is_latest_version: Annotated[
        bool, Field(description="False when the document has been revised since.")
    ]


class ApplicationOut(BaseModel):
    """List representation. The job description is left out; fetch the application for it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company: str
    role_title: str
    location: str | None
    work_mode: WorkMode | None
    employment_type: str | None
    posting_url: str | None
    source: str | None
    external_id: str | None
    status: ApplicationStatus
    status_changed_at: datetime
    applied_at: datetime | None
    notes: str | None
    extra: dict[str, JsonValue]
    created_at: datetime
    updated_at: datetime


class ApplicationDetailOut(ApplicationOut):
    job_description: str | None
    documents: list[LinkedDocumentOut]
    events: Annotated[list[EventOut], Field(description="The timeline, newest first.")]

    @classmethod
    def from_parts(
        cls,
        application: Application,
        events: Sequence[ApplicationEvent],
        documents: Sequence[tuple[Document, DocumentVersion]],
    ) -> ApplicationDetailOut:
        summary = ApplicationOut.model_validate(application)
        return cls(
            **summary.model_dump(),
            job_description=application.job_description,
            documents=[
                LinkedDocumentOut(
                    document_id=document.id,
                    kind=DocumentKind(document.kind),
                    title=document.title,
                    version_id=version.id,
                    version_number=version.version_number,
                    filename=version.filename,
                    is_latest_version=version.version_number == document.latest_version_number,
                )
                for document, version in documents
            ],
            events=[EventOut.model_validate(event) for event in events],
        )


class ApplicationStatsOut(BaseModel):
    total: int
    open: Annotated[int, Field(description="Applications not accepted, rejected or withdrawn.")]
    by_status: dict[ApplicationStatus, int]
