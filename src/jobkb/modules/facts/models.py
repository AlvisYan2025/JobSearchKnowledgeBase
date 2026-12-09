import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from jobkb.core.db import Base, TimestampMixin, new_id


class Fact(TimestampMixin, Base):
    """One fact, addressed by (category, key), e.g. ("work_authorization", "us_status").

    The value is free-form JSON so a fact can be a string, a number, a list of past
    employers or a structured address without a schema change.
    """

    __tablename__ = "facts"
    __table_args__ = (UniqueConstraint("user_id", "category", "key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(64))
    # none_as_null=False: a JSON null is a legitimate value and is stored as such.
    value: Mapped[Any] = mapped_column(JSONB(none_as_null=False))
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    description: Mapped[str | None] = mapped_column(Text)
