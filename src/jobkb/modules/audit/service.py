import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.logging import request_id_var
from jobkb.core.pagination import PageParams, created_at_key, id_key, paginate
from jobkb.core.security import Principal
from jobkb.modules.audit.models import AuditEvent

logger = logging.getLogger("jobkb.audit")


class AuditLog:
    """Records audit events in the caller's transaction.

    Because the event shares the transaction with the change it describes, an event
    is stored if and only if the change is.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        api_key_id: uuid.UUID | None = None,
    ) -> None:
        self._session = session
        self._user_id = user_id
        self._api_key_id = api_key_id

    @classmethod
    def for_principal(cls, session: AsyncSession, principal: Principal) -> AuditLog:
        return cls(session, user_id=principal.user_id, api_key_id=principal.api_key_id)

    def record(
        self,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | str | None = None,
        **detail: Any,
    ) -> None:
        resource = str(resource_id) if resource_id is not None else None
        self._session.add(
            AuditEvent(
                user_id=self._user_id,
                api_key_id=self._api_key_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource,
                request_id=request_id_var.get(),
                detail=detail or None,
            )
        )
        logger.info(
            "audit %s",
            action,
            extra={
                "action": action,
                "user_id": str(self._user_id),
                "api_key_id": str(self._api_key_id) if self._api_key_id else None,
                "resource_type": resource_type,
                "resource_id": resource,
            },
        )

    async def list_events(
        self,
        params: PageParams,
        *,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> tuple[list[AuditEvent], str | None]:
        statement = select(AuditEvent).where(AuditEvent.user_id == self._user_id)
        if action is not None:
            statement = statement.where(AuditEvent.action == action)
        if resource_type is not None:
            statement = statement.where(AuditEvent.resource_type == resource_type)
        if resource_id is not None:
            statement = statement.where(AuditEvent.resource_id == resource_id)
        return await paginate(
            self._session,
            statement,
            keys=[created_at_key(AuditEvent.created_at), id_key(AuditEvent.id)],
            params=params,
        )
