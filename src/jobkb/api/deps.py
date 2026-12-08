"""FastAPI dependencies shared by every module's routes."""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.errors import UnauthorizedError
from jobkb.core.idempotency import IDEMPOTENCY_HEADER, MAX_KEY_LENGTH, Idempotency
from jobkb.core.pagination import PageParams, page_params
from jobkb.core.security import Principal, Scope
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.identity.service import IdentityService


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One transaction per request: committed on success, rolled back on any error."""
    database: Database = request.app.state.db
    async with database.session() as session:
        yield session


# scope="function" ends the transaction before the response is sent. A client must
# never receive a success response for a write that then fails to commit, and a
# follow-up request must be able to see what the previous one wrote.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]

_bearer = HTTPBearer(
    auto_error=False,
    bearerFormat="API key",
    description="Send the API key as `Authorization: Bearer jkb_...`.",
)
_api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="Alternative to the Authorization header.",
)


async def get_principal(
    session: SessionDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    header_key: Annotated[str | None, Depends(_api_key_header)],
) -> Principal:
    raw_key = bearer.credentials if bearer is not None else header_key
    if not raw_key:
        raise UnauthorizedError(
            "Authentication is required. Send your API key as 'Authorization: Bearer <key>'.",
            code="missing_api_key",
        )
    return await IdentityService(session).authenticate(raw_key)


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require_scopes(*scopes: Scope) -> Callable[[Principal], Awaitable[Principal]]:
    async def dependency(principal: PrincipalDep) -> Principal:
        principal.require(*scopes)
        return principal

    return dependency


ReadPrincipal = Annotated[Principal, Depends(require_scopes(Scope.READ))]
WritePrincipal = Annotated[Principal, Depends(require_scopes(Scope.WRITE))]
AdminPrincipal = Annotated[Principal, Depends(require_scopes(Scope.ADMIN))]

PageDep = Annotated[PageParams, Depends(page_params)]


def get_audit_log(session: SessionDep, principal: PrincipalDep) -> AuditLog:
    return AuditLog.for_principal(session, principal)


AuditDep = Annotated[AuditLog, Depends(get_audit_log)]


def get_idempotency(
    request: Request,
    session: SessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias=IDEMPOTENCY_HEADER,
            min_length=1,
            max_length=MAX_KEY_LENGTH,
            description=(
                "Optional. A unique value per operation. Repeating a request with the same "
                "key returns the original response instead of doing the work twice."
            ),
        ),
    ] = None,
) -> Idempotency:
    return Idempotency(
        session,
        user_id=principal.user_id,
        key=idempotency_key,
        method=request.method,
        path=request.url.path,
        ttl=timedelta(hours=settings.idempotency_ttl_hours),
    )


IdempotencyDep = Annotated[Idempotency, Depends(get_idempotency)]
