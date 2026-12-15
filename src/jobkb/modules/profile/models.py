"""The interview profile: a person-level view plus one row per user-defined area.

An area's key is the definition. The first save creates it, so an agent can record
``system_design`` before anyone has declared that field. The label is only a display
name and can change without breaking the key.
"""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from jobkb.core.db import Base, TimestampMixin, new_id


class InterviewProfile(TimestampMixin, Base):
    """Readiness of the person as a whole, separate from any one practice area."""

    __tablename__ = "interview_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    readiness: Mapped[str | None] = mapped_column(String(20))
    readiness_summary: Mapped[str | None] = mapped_column(Text)
    additional: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class InterviewArea(TimestampMixin, Base):
    """One practice area, such as ``dsa`` or ``product_sense``.

    Every profession uses this same shape, so a new kind of area needs no migration.
    """

    __tablename__ = "interview_areas"
    __table_args__ = (
        UniqueConstraint("user_id", "key"),
        Index("ix_interview_areas_user_id_position", "user_id", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(200))
    readiness: Mapped[str | None] = mapped_column(String(20))
    summary: Mapped[str | None] = mapped_column(Text)
    strengths: Mapped[str | None] = mapped_column(Text)
    gaps: Mapped[str | None] = mapped_column(Text)
    practice: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    position: Mapped[int] = mapped_column(Integer)
    additional: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
