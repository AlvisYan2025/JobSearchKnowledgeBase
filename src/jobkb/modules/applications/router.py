import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from jobkb.api.deps import IdempotencyDep, PageDep, PrincipalDep, SessionDep
from jobkb.core.pagination import Page
from jobkb.modules.applications.models import ApplicationStatus
from jobkb.modules.applications.schemas import (
    ApplicationCreate,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationStatsOut,
    ApplicationUpdate,
    AssessmentUpdate,
    DocumentRef,
    EventCreate,
    EventOut,
    Timestamp,
)
from jobkb.modules.applications.service import ApplicationDetail, ApplicationService

router = APIRouter(prefix="/applications", tags=["applications"])


def get_application_service(session: SessionDep, principal: PrincipalDep) -> ApplicationService:
    return ApplicationService(session, principal)


ServiceDep = Annotated[ApplicationService, Depends(get_application_service)]


def to_detail_out(detail: ApplicationDetail) -> ApplicationDetailOut:
    return ApplicationDetailOut.from_parts(
        detail.application, detail.events, detail.documents, detail.assessment
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ApplicationDetailOut,
    summary="Record an application",
    description=(
        "Send an `Idempotency-Key` header so a retry cannot record the application "
        "twice. Independently of that, an open application for the same company and "
        "role is reported as a 409 `duplicate_application` unless `allow_duplicate` "
        "is set."
    ),
)
async def create_application(
    payload: ApplicationCreate, service: ServiceDep, idempotency: IdempotencyDep
) -> Response:
    async def action() -> ApplicationDetailOut:
        return to_detail_out(await service.create(payload))

    return await idempotency.run(
        payload=payload.model_dump(mode="json"),
        status_code=status.HTTP_201_CREATED,
        action=action,
    )


@router.get("", summary="List applications, most recently recorded first")
async def list_applications(
    service: ServiceDep,
    page: PageDep,
    status_: Annotated[
        list[ApplicationStatus] | None,
        Query(alias="status", description="Repeat to match any of several statuses."),
    ] = None,
    open_: Annotated[
        bool,
        Query(alias="open", description="Only applications that are still in progress."),
    ] = False,
    company: Annotated[
        str | None, Query(max_length=200, description="Part of the company name.")
    ] = None,
    q: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Search company, role, location, notes and job description.",
        ),
    ] = None,
    applied_from: Annotated[
        Timestamp | None, Query(description="Applied at or after this date or time.")
    ] = None,
    applied_to: Annotated[
        Timestamp | None, Query(description="Applied at or before this date or time.")
    ] = None,
) -> Page[ApplicationOut]:
    applications, next_cursor = await service.list_applications(
        page,
        statuses=status_ or (),
        open_only=open_,
        company=company,
        query=q,
        applied_from=applied_from,
        applied_to=applied_to,
    )
    return Page(
        items=[ApplicationOut.model_validate(application) for application in applications],
        next_cursor=next_cursor,
    )


@router.get("/stats", summary="Count applications by status")
async def get_application_stats(service: ServiceDep) -> ApplicationStatsOut:
    stats = await service.stats()
    return ApplicationStatsOut(total=stats.total, open=stats.open, by_status=stats.by_status)


@router.get(
    "/{application_id}",
    summary="Get an application with its timeline and submitted documents",
)
async def get_application(application_id: uuid.UUID, service: ServiceDep) -> ApplicationDetailOut:
    return to_detail_out(await service.get(application_id))


@router.patch(
    "/{application_id}",
    summary="Update an application's details",
    description=(
        "Only the fields sent are changed; send `null` to clear one. The status is not "
        "changed here: add a `status_change` event, so the timeline stays complete."
    ),
)
async def update_application(
    application_id: uuid.UUID, patch: ApplicationUpdate, service: ServiceDep
) -> ApplicationDetailOut:
    return to_detail_out(await service.update(application_id, patch))


@router.delete(
    "/{application_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an application and its timeline",
    description=(
        "For an application that ended, prefer a `status_change` to `withdrawn` or "
        "`rejected`: the history is usually worth keeping."
    ),
)
async def delete_application(application_id: uuid.UUID, service: ServiceDep) -> Response:
    await service.delete(application_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/{application_id}/assessment",
    summary="Save an agent's assessment of an application",
    description=(
        "Updates only the fields sent. A list, when sent, replaces that list. "
        "`null` clears a field. Fields left out stay, so one save can record the "
        "match score and a later save can record preparation without wiping it."
    ),
)
async def save_application_assessment(
    application_id: uuid.UUID, patch: AssessmentUpdate, service: ServiceDep
) -> ApplicationDetailOut:
    return to_detail_out(await service.save_assessment(application_id, patch))


@router.delete(
    "/{application_id}/assessment",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Clear an application's assessment",
)
async def clear_application_assessment(application_id: uuid.UUID, service: ServiceDep) -> Response:
    await service.clear_assessment(application_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{application_id}/events",
    status_code=status.HTTP_201_CREATED,
    response_model=ApplicationDetailOut,
    summary="Add to the timeline, or change the status",
    description=(
        "A `status_change` event moves the application to `status`. Other types "
        "(note, contact, assessment, interview, follow_up, offer, other) only add "
        "an entry. Returns the updated application."
    ),
)
async def add_application_event(
    application_id: uuid.UUID,
    payload: EventCreate,
    service: ServiceDep,
    idempotency: IdempotencyDep,
) -> Response:
    async def action() -> ApplicationDetailOut:
        return to_detail_out(await service.add_event(application_id, payload))

    return await idempotency.run(
        payload=payload.model_dump(mode="json"),
        status_code=status.HTTP_201_CREATED,
        action=action,
    )


@router.get("/{application_id}/events", summary="List an application's timeline, newest first")
async def list_application_events(application_id: uuid.UUID, service: ServiceDep) -> list[EventOut]:
    detail = await service.get(application_id)
    return [EventOut.model_validate(event) for event in detail.events]


@router.put(
    "/{application_id}/documents",
    summary="Attach a document version to an application",
    description=(
        "Records which version was submitted. Without `version_number` the current "
        "version is pinned. Attaching a document again replaces the pinned version."
    ),
)
async def link_application_document(
    application_id: uuid.UUID, ref: DocumentRef, service: ServiceDep
) -> ApplicationDetailOut:
    return to_detail_out(await service.link_document(application_id, ref))


@router.delete(
    "/{application_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Detach a document from an application",
)
async def unlink_application_document(
    application_id: uuid.UUID, document_id: uuid.UUID, service: ServiceDep
) -> Response:
    await service.unlink_document(application_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
