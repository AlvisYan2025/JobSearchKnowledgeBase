from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from jobkb.api.deps import PageDep, PrincipalDep, SessionDep
from jobkb.core.pagination import Page
from jobkb.modules.facts.schemas import (
    SLUG_PATTERN,
    FactBulkPut,
    FactBulkResult,
    FactCategoryOut,
    FactOut,
    FactPut,
)
from jobkb.modules.facts.service import FactService

router = APIRouter(prefix="/facts", tags=["facts"])

CategoryPath = Annotated[str, Path(pattern=SLUG_PATTERN, examples=["work_authorization"])]
KeyPath = Annotated[str, Path(pattern=SLUG_PATTERN, examples=["us_status"])]


def get_fact_service(session: SessionDep, principal: PrincipalDep) -> FactService:
    return FactService(session, principal)


ServiceDep = Annotated[FactService, Depends(get_fact_service)]


@router.get(
    "",
    summary="List facts, alphabetically by category and key",
    description=(
        "Sensitive facts are always listed, so an agent knows they exist, but their "
        "values are withheld (`redacted: true`) unless the API key has the "
        "`sensitive` scope."
    ),
)
async def list_facts(
    service: ServiceDep,
    page: PageDep,
    category: Annotated[
        str | None, Query(pattern=SLUG_PATTERN, description="Only facts in this category.")
    ] = None,
) -> Page[FactOut]:
    facts, next_cursor = await service.list_facts(page, category=category)
    return Page(
        items=[
            FactOut.from_fact(fact, reveal_sensitive=service.reveals_sensitive) for fact in facts
        ],
        next_cursor=next_cursor,
    )


@router.put(
    "",
    summary="Create or replace several facts at once",
    description="All-or-nothing: if any fact is rejected, none are saved.",
)
async def put_facts(payload: FactBulkPut, service: ServiceDep) -> FactBulkResult:
    facts, created = await service.put_many(payload.facts)
    return FactBulkResult(
        created=created,
        updated=len(facts) - created,
        facts=[
            FactOut.from_fact(fact, reveal_sensitive=service.reveals_sensitive) for fact in facts
        ],
    )


@router.get("/categories", summary="List categories with the number of facts in each")
async def list_fact_categories(service: ServiceDep) -> list[FactCategoryOut]:
    return [
        FactCategoryOut(category=category, count=count)
        for category, count in await service.categories()
    ]


@router.get(
    "/{category}/{key}",
    summary="Get one fact",
    description="Answers 403 for a sensitive fact when the key lacks the `sensitive` scope.",
)
async def get_fact(category: CategoryPath, key: KeyPath, service: ServiceDep) -> FactOut:
    fact = await service.get(category, key)
    return FactOut.from_fact(fact, reveal_sensitive=service.reveals_sensitive)


@router.put(
    "/{category}/{key}",
    summary="Create or replace one fact",
    description="Idempotent by nature: repeating the request leaves the same result.",
    responses={status.HTTP_201_CREATED: {"model": FactOut, "description": "Fact created"}},
)
async def put_fact(
    category: CategoryPath,
    key: KeyPath,
    payload: FactPut,
    response: Response,
    service: ServiceDep,
) -> FactOut:
    fact, created = await service.put(
        category,
        key,
        value=payload.value,
        sensitive=payload.sensitive,
        description=payload.description,
        description_given="description" in payload.model_fields_set,
    )
    if created:
        response.status_code = status.HTTP_201_CREATED
    return FactOut.from_fact(fact, reveal_sensitive=service.reveals_sensitive)


@router.delete(
    "/{category}/{key}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete one fact"
)
async def delete_fact(category: CategoryPath, key: KeyPath, service: ServiceDep) -> Response:
    await service.delete(category, key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
