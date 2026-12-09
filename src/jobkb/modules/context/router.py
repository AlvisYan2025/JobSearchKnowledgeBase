from typing import Annotated

from fastapi import APIRouter, Depends, Query

from jobkb.api.deps import PrincipalDep, SessionDep
from jobkb.modules.applications.router import get_application_service
from jobkb.modules.applications.service import ApplicationService
from jobkb.modules.context.schemas import (
    DEFAULT_MAX_DOCUMENT_CHARS,
    DEFAULT_RECENT_APPLICATIONS,
    MAX_DOCUMENT_CHARS,
    MAX_RECENT_APPLICATIONS,
    ContextOut,
)
from jobkb.modules.context.service import ContextService
from jobkb.modules.documents.router import get_document_service
from jobkb.modules.documents.service import DocumentService
from jobkb.modules.facts.router import get_fact_service
from jobkb.modules.facts.service import FactService

router = APIRouter(tags=["context"])


def get_context_service(
    session: SessionDep,
    principal: PrincipalDep,
    documents: Annotated[DocumentService, Depends(get_document_service)],
    facts: Annotated[FactService, Depends(get_fact_service)],
    applications: Annotated[ApplicationService, Depends(get_application_service)],
) -> ContextService:
    return ContextService(
        session, principal, documents=documents, facts=facts, applications=applications
    )


@router.get(
    "/context",
    summary="Everything an agent needs to start: profile, primary documents, facts, applications",
    description=(
        "One call instead of several. Returns the user, what this API key may do, the "
        "primary document of each kind (with its text), every fact grouped by "
        "category, and an overview of applications. Sensitive facts are listed with "
        "their values withheld unless the key has the `sensitive` scope."
    ),
)
async def get_context(
    service: Annotated[ContextService, Depends(get_context_service)],
    include_document_text: Annotated[
        bool, Query(description="Set to false for a lighter response without document text.")
    ] = True,
    max_document_chars: Annotated[
        int,
        Query(ge=1, le=MAX_DOCUMENT_CHARS, description="Cut each document's text at this length."),
    ] = DEFAULT_MAX_DOCUMENT_CHARS,
    recent_applications: Annotated[
        int,
        Query(ge=0, le=MAX_RECENT_APPLICATIONS, description="How many recent applications."),
    ] = DEFAULT_RECENT_APPLICATIONS,
) -> ContextOut:
    return await service.build(
        include_document_text=include_document_text,
        max_document_chars=max_document_chars,
        recent_applications=recent_applications,
    )
