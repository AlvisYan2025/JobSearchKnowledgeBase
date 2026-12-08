import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from jobkb.core.security import Scope


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[Scope]
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


class ApiKeyCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=100, examples=["resume-agent"])]
    scopes: Annotated[
        list[Scope],
        Field(min_length=1, description="What the key may do.", examples=[["read"]]),
    ]
    expires_in_days: Annotated[
        int | None,
        Field(ge=1, le=3650, description="Leave empty for a key that does not expire."),
    ] = None


class ApiKeyCreated(ApiKeyOut):
    key: Annotated[
        str, Field(description="The secret. Shown only in this response; store it safely.")
    ]


class MeOut(BaseModel):
    user: UserOut
    api_key: ApiKeyOut | None
    scopes: list[Scope]
