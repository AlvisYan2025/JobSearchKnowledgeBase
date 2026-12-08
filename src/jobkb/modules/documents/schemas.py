import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from jobkb.modules.documents.models import (
    Document,
    DocumentKind,
    DocumentVersion,
    ExtractionStatus,
)

MAX_TAGS = 20
MAX_TAG_LENGTH = 50


class DocumentVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_number: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    extraction_status: ExtractionStatus
    notes: str | None
    created_at: datetime


class DocumentOut(BaseModel):
    id: uuid.UUID
    kind: DocumentKind
    title: str
    description: str | None
    tags: list[str]
    is_primary: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    latest_version: DocumentVersionOut

    @classmethod
    def from_parts(cls, document: Document, latest_version: DocumentVersion) -> DocumentOut:
        return cls(
            id=document.id,
            kind=DocumentKind(document.kind),
            title=document.title,
            description=document.description,
            tags=document.tags,
            is_primary=document.is_primary,
            archived_at=document.archived_at,
            created_at=document.created_at,
            updated_at=document.updated_at,
            latest_version=DocumentVersionOut.model_validate(latest_version),
        )


class DocumentUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    description: Annotated[str | None, Field(max_length=5000)] = None
    tags: Annotated[list[str] | None, Field(max_length=MAX_TAGS)] = None
    is_primary: Annotated[
        bool | None,
        Field(description="Making a document primary demotes the previous primary of its kind."),
    ] = None
    archived: Annotated[
        bool | None,
        Field(description="Archive (hide from lists by default) or restore the document."),
    ] = None


class DocumentTextOut(BaseModel):
    document_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    kind: DocumentKind
    title: str
    filename: str
    extraction_status: ExtractionStatus
    text: Annotated[
        str | None,
        Field(description="Null unless extraction_status is 'ok'; use the download instead."),
    ]
    char_count: int


class DownloadUrlOut(BaseModel):
    url: str
    expires_in: Annotated[int, Field(description="Seconds until the URL stops working.")]
