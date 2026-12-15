import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from jobkb.core.db import Base, TimestampMixin, new_id, utcnow


class ApplicationStatus(StrEnum):
    SAVED = "saved"  # of interest, not applied yet
    APPLIED = "applied"
    SCREENING = "screening"  # recruiter or phone screen
    INTERVIEW = "interview"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


# Statuses that end an application. Leaving one requires an explicit reopen.
CLOSED_STATUSES: frozenset[ApplicationStatus] = frozenset(
    {ApplicationStatus.ACCEPTED, ApplicationStatus.REJECTED, ApplicationStatus.WITHDRAWN}
)


class WorkMode(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"


class EventType(StrEnum):
    STATUS_CHANGE = "status_change"
    NOTE = "note"
    CONTACT = "contact"  # a message or call with the company
    ASSESSMENT = "assessment"  # take-home, coding test
    INTERVIEW = "interview"
    FOLLOW_UP = "follow_up"
    OFFER = "offer"
    OTHER = "other"


class Application(TimestampMixin, Base):
    __tablename__ = "applications"
    __table_args__ = (
        Index("ix_applications_user_id_status", "user_id", "status"),
        Index("ix_applications_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    company: Mapped[str] = mapped_column(String(200))
    role_title: Mapped[str] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    work_mode: Mapped[str | None] = mapped_column(String(20))
    employment_type: Mapped[str | None] = mapped_column(String(50))
    posting_url: Mapped[str | None] = mapped_column(String(2000))
    source: Mapped[str | None] = mapped_column(String(100))  # e.g. "linkedin", "referral"
    external_id: Mapped[str | None] = mapped_column(String(200))  # the employer's job ID
    # A snapshot: postings are taken down, and this is what the application answered.
    job_description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    # Anything without a dedicated column: salary range, referrer, recruiter name...
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class ApplicationEvent(Base):
    """One entry in an application's timeline. Entries are only ever added."""

    __tablename__ = "application_events"
    __table_args__ = (
        Index("ix_application_events_application_id_occurred_at", "application_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(30))
    # When it happened (or is scheduled to), as opposed to when it was recorded.
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ApplicationDocument(Base):
    """Which exact version of a document was submitted with an application.

    The foreign keys to documents deliberately do not cascade: a document that was
    sent with an application cannot be deleted permanently, only archived.
    """

    __tablename__ = "application_documents"
    __table_args__ = (Index("ix_application_documents_document_version_id", "document_version_id"),)

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), primary_key=True
    )
    # One version per document per application: relinking replaces the version.
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ApplicationAssessment(TimestampMixin, Base):
    """The current agent-written view of one application.

    Kept off the application row so listing applications does not load the write-up.
    There is one row, replaced in place; earlier scores live only in the audit log.
    """

    __tablename__ = "application_assessments"
    __table_args__ = (Index("ix_application_assessments_user_id", "user_id"),)

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    match_score: Mapped[int | None] = mapped_column(Integer)
    match_summary: Mapped[str | None] = mapped_column(Text)
    hiring_steps: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    preparation: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    additional: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
