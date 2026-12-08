from typing import Annotated

from fastapi import APIRouter, Query

from jobkb.api.deps import AdminPrincipal, PageDep, SessionDep
from jobkb.core.pagination import Page
from jobkb.modules.audit.schemas import AuditEventOut
from jobkb.modules.audit.service import AuditLog

router = APIRouter(tags=["audit"])


@router.get("/audit-events", summary="List audit events, newest first")
async def list_audit_events(
    session: SessionDep,
    principal: AdminPrincipal,
    page: PageDep,
    action: Annotated[str | None, Query(description="For example `document.download`.")] = None,
    resource_type: Annotated[str | None, Query()] = None,
    resource_id: Annotated[str | None, Query()] = None,
) -> Page[AuditEventOut]:
    events, next_cursor = await AuditLog.for_principal(session, principal).list_events(
        page, action=action, resource_type=resource_type, resource_id=resource_id
    )
    return Page(
        items=[AuditEventOut.model_validate(event) for event in events],
        next_cursor=next_cursor,
    )
