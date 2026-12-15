import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, JsonValue

from jobkb.core.security import Scope
from jobkb.modules.applications.schemas import ApplicationOut, ApplicationStatsOut
from jobkb.modules.documents.models import DocumentKind, ExtractionStatus
from jobkb.modules.identity.schemas import UserOut
from jobkb.modules.profile.schemas import InterviewProfileOut

DEFAULT_MAX_DOCUMENT_CHARS = 20_000
MAX_DOCUMENT_CHARS = 200_000
DEFAULT_RECENT_APPLICATIONS = 10
MAX_RECENT_APPLICATIONS = 50


class ContextDocumentOut(BaseModel):
    document_id: uuid.UUID
    kind: DocumentKind
    title: str
    description: str | None
    tags: list[str]
    version_number: int
    filename: str
    extraction_status: ExtractionStatus
    text: Annotated[
        str | None,
        Field(description="The document's text. Null when not requested or not extractable."),
    ]
    char_count: Annotated[int, Field(description="Length of the full text.")]
    truncated: Annotated[
        bool,
        Field(description="True when `text` was cut short; fetch the document text for all of it."),
    ]


class ContextFactOut(BaseModel):
    value: Annotated[JsonValue, Field(description="Null when `redacted` is true.")]
    redacted: Annotated[
        bool,
        Field(
            description=(
                "True when the fact is sensitive and this API key may not see it. "
                "The fact exists: ask the user for the value instead of guessing."
            )
        ),
    ]
    description: str | None


class ContextApplicationsOut(BaseModel):
    stats: ApplicationStatsOut
    recent: Annotated[list[ApplicationOut], Field(description="Most recently recorded first.")]


class ContextOut(BaseModel):
    user: UserOut
    scopes: Annotated[list[Scope], Field(description="What this API key is allowed to do.")]
    primary_documents: Annotated[
        list[ContextDocumentOut],
        Field(description="The user's default document of each kind, e.g. their main resume."),
    ]
    facts: Annotated[
        dict[str, dict[str, ContextFactOut]],
        Field(description="Facts by category, then by key."),
    ]
    applications: ContextApplicationsOut
    interview_profile: Annotated[
        InterviewProfileOut,
        Field(
            description=(
                "Overall interview readiness and the practice areas this user has saved. "
                "Per-application assessments are not included."
            )
        ),
    ]
    generated_at: datetime
