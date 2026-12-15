"""The shape of an interview profile. Areas differ by person; this shape does not."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from jobkb.modules.applications.schemas import (
    MAX_ASSESSMENT_ITEMS,
    Extra,
    NoteText,
    ShortText,
    SummaryText,
)
from jobkb.modules.profile.models import InterviewArea, InterviewProfile

MAX_AREAS = 50


class Readiness(StrEnum):
    NOT_READY = "not_ready"
    DEVELOPING = "developing"
    READY = "ready"
    STRONG = "strong"


class PracticeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: ShortText
    detail: NoteText | None = None


class ProfileUpdate(BaseModel):
    """Person-level readiness only. Practice areas are saved on their own."""

    model_config = ConfigDict(extra="forbid")

    readiness: Readiness | None = None
    readiness_summary: SummaryText | None = None
    additional: Extra | None = None


class AreaUpdate(BaseModel):
    """One area. Omitted fields stay; ``null`` clears a field; ``practice`` replaces that list."""

    model_config = ConfigDict(extra="forbid")

    label: ShortText | None = None
    readiness: Readiness | None = None
    summary: SummaryText | None = None
    strengths: NoteText | None = None
    gaps: NoteText | None = None
    practice: Annotated[list[PracticeItem] | None, Field(max_length=MAX_ASSESSMENT_ITEMS)] = None
    position: Annotated[int | None, Field(ge=0, le=10_000)] = None
    additional: Extra | None = None

    @model_validator(mode="after")
    def label_is_not_cleared(self) -> Self:
        if "label" in self.model_fields_set and self.label is None:
            raise ValueError("label cannot be cleared")
        return self


class AreaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    readiness: Readiness | None
    summary: str | None
    strengths: str | None
    gaps: str | None
    practice: list[PracticeItem]
    position: int
    additional: dict[str, JsonValue]


class InterviewProfileOut(BaseModel):
    readiness: Readiness | None
    readiness_summary: str | None
    additional: dict[str, JsonValue]
    areas: list[AreaOut]

    @classmethod
    def from_parts(
        cls, profile: InterviewProfile | None, areas: Sequence[InterviewArea]
    ) -> InterviewProfileOut:
        return cls(
            readiness=Readiness(profile.readiness)
            if profile is not None and profile.readiness
            else None,
            readiness_summary=profile.readiness_summary if profile is not None else None,
            additional=profile.additional if profile is not None else {},
            areas=[AreaOut.model_validate(area) for area in areas],
        )
