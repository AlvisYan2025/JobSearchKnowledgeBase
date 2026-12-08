import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from jobkb.core.db import Base, TimestampMixin, new_id, utcnow


class DocumentKind(StrEnum):
    RESUME = "resume"
    COVER_LETTER_TEMPLATE = "cover_letter_template"
    COVER_LETTER = "cover_letter"
    TRANSCRIPT = "transcript"
    CERTIFICATE = "certificate"
    PORTFOLIO = "portfolio"
    REFERENCE = "reference"
    OTHER = "other"


class ExtractionStatus(StrEnum):
    OK = "ok"  # text was extracted
    EMPTY = "empty"  # readable, but contains no text (e.g. a scanned image)
    UNSUPPORTED = "unsupported"  # not a format we extract text from
    FAILED = "failed"  # looked like a supported format but could not be read


class Document(TimestampMixin, Base):
    """A logical document, e.g. "Backend resume". Its content lives in versions."""

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_user_id_kind", "user_id", "kind"),
        Index("ix_documents_tags", "tags", postgresql_using="gin"),
        # At most one live primary document per kind, enforced by the database so
        # that concurrent requests cannot create two.
        Index(
            "uq_documents_primary_per_kind",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("is_primary AND archived_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(50)), default=list, server_default="{}")
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    latest_version_number: Mapped[int] = mapped_column(Integer)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentVersion(Base):
    """One immutable upload. Editing a document means adding a version, never
    changing one, so an application can always point at exactly what was sent."""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    # Lookups by document are served by the unique (document_id, version_number) index.
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    version_number: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    extraction_status: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
