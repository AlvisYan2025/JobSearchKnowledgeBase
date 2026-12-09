import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from jobkb.modules.facts.models import Fact

# Lower-case identifiers such as "work_authorization" or "linkedin-url".
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_\-]{0,63}$"
MAX_VALUE_BYTES = 64 * 1024
MAX_BULK_FACTS = 200

Slug = Annotated[str, Field(pattern=SLUG_PATTERN)]


class FactOut(BaseModel):
    id: uuid.UUID
    category: str
    key: str
    value: Annotated[JsonValue, Field(description="Null when `redacted` is true.")]
    sensitive: bool
    redacted: Annotated[
        bool,
        Field(
            description=(
                "True when the fact is sensitive and this API key lacks the `sensitive` "
                "scope. The fact exists, but its value is withheld: ask the user for it."
            )
        ),
    ]
    description: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_fact(cls, fact: Fact, *, reveal_sensitive: bool) -> FactOut:
        redacted = fact.sensitive and not reveal_sensitive
        return cls(
            id=fact.id,
            category=fact.category,
            key=fact.key,
            value=None if redacted else fact.value,
            sensitive=fact.sensitive,
            redacted=redacted,
            description=fact.description,
            created_at=fact.created_at,
            updated_at=fact.updated_at,
        )


class FactPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Annotated[
        JsonValue,
        Field(
            description="Any JSON value: string, number, boolean, list or object.",
            examples=["US citizen", {"min": 150000, "currency": "USD"}],
        ),
    ]
    sensitive: Annotated[
        bool | None,
        Field(
            description=(
                "Sensitive facts are only readable with the `sensitive` scope. "
                "Omit to keep the current setting (false for a new fact)."
            )
        ),
    ] = None
    description: Annotated[
        str | None,
        Field(max_length=1000, description="A note on what the fact means or when to use it."),
    ] = None


class FactBulkItem(FactPut):
    category: Slug
    key: Slug


class FactBulkPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: Annotated[list[FactBulkItem], Field(min_length=1, max_length=MAX_BULK_FACTS)]


class FactBulkResult(BaseModel):
    created: int
    updated: int
    facts: list[FactOut]


class FactCategoryOut(BaseModel):
    category: str
    count: int
