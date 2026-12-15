"""What each tool call runs in: one transaction, one authenticated caller, the services."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.adapters.blob import BlobStore
from jobkb.config import Settings
from jobkb.core.db import Database
from jobkb.core.errors import AppError, UnauthorizedError
from jobkb.core.security import Principal
from jobkb.modules.applications.service import ApplicationService
from jobkb.modules.context.service import ContextService
from jobkb.modules.documents.service import DocumentService
from jobkb.modules.facts.service import FactService
from jobkb.modules.identity.service import IdentityService
from jobkb.modules.profile.service import ProfileService

# Where the HTTP endpoint leaves the caller it authenticated, for the tools to pick up.
PRINCIPAL_SCOPE_KEY = "jobkb.principal"

ToolContext = Context[Any, Any]
PrincipalResolver = Callable[[ToolContext, AsyncSession], Awaitable[Principal]]


async def principal_from_http_request(ctx: ToolContext, session: AsyncSession) -> Principal:
    """The caller authenticated by the HTTP endpoint for this very request."""
    request = ctx.request_context.request
    scope = getattr(request, "scope", None) or {}
    principal = scope.get(PRINCIPAL_SCOPE_KEY)
    if not isinstance(principal, Principal):
        # Fail closed: a tool must never run without a known caller.
        raise UnauthorizedError("This request is not authenticated.", code="missing_api_key")
    return principal


def principal_from_api_key(raw_key: str) -> PrincipalResolver:
    """For stdio, where one process serves one key. Checked on every call, so a
    revoked or expired key stops working without restarting the agent."""

    async def resolve(ctx: ToolContext, session: AsyncSession) -> Principal:
        return await IdentityService(session).authenticate(raw_key)

    return resolve


@dataclass(frozen=True)
class ToolScope:
    session: AsyncSession
    principal: Principal
    settings: Settings
    blob_store: BlobStore

    @cached_property
    def documents(self) -> DocumentService:
        return DocumentService(
            self.session,
            self.principal,
            self.blob_store,
            max_upload_bytes=self.settings.max_upload_bytes,
            presigned_url_ttl_seconds=self.settings.presigned_url_ttl_seconds,
        )

    @cached_property
    def facts(self) -> FactService:
        return FactService(self.session, self.principal)

    @cached_property
    def applications(self) -> ApplicationService:
        return ApplicationService(self.session, self.principal)

    @cached_property
    def profile(self) -> ProfileService:
        return ProfileService(self.session, self.principal)

    @cached_property
    def context(self) -> ContextService:
        return ContextService(
            self.session,
            self.principal,
            documents=self.documents,
            facts=self.facts,
            applications=self.applications,
        )


def describe_error(exc: AppError) -> str:
    """``code: detail {extras}``. The code comes first so an agent can branch on it."""
    message = f"{exc.code}: {exc.detail}" if exc.detail else exc.code
    if exc.extensions:
        message += f" {json.dumps(exc.extensions, default=str)}"
    return message


def describe_validation_error(exc: ValidationError) -> str:
    problems = [
        f"{'.'.join(str(part) for part in error['loc']) or 'input'}: {error['msg']}"
        for error in exc.errors()
    ]
    return "validation_error: " + "; ".join(problems)


class McpRuntime:
    def __init__(
        self,
        *,
        settings: Settings,
        database: Database,
        blob_store: BlobStore,
        resolve_principal: PrincipalResolver,
    ) -> None:
        self._settings = settings
        self._database = database
        self._blob_store = blob_store
        self._resolve_principal = resolve_principal

    @asynccontextmanager
    async def scope(self, ctx: ToolContext) -> AsyncIterator[ToolScope]:
        """One unit of work per tool call: committed if the tool succeeds, rolled back
        if it fails. Expected failures are reported to the agent as tool errors."""
        try:
            async with self._database.session() as session:
                principal = await self._resolve_principal(ctx, session)
                yield ToolScope(session, principal, self._settings, self._blob_store)
        except AppError as exc:
            raise ToolError(describe_error(exc)) from exc
        except ValidationError as exc:
            raise ToolError(describe_validation_error(exc)) from exc
