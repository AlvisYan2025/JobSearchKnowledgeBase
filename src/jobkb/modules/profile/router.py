from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status

from jobkb.api.deps import PrincipalDep, SessionDep
from jobkb.modules.facts.schemas import SLUG_PATTERN
from jobkb.modules.profile.schemas import AreaUpdate, InterviewProfileOut, ProfileUpdate
from jobkb.modules.profile.service import ProfileService

router = APIRouter(prefix="/profile", tags=["interview profile"])

AreaKey = Annotated[str, Path(pattern=SLUG_PATTERN, examples=["system_design"])]


def get_profile_service(session: SessionDep, principal: PrincipalDep) -> ProfileService:
    return ProfileService(session, principal)


ServiceDep = Annotated[ProfileService, Depends(get_profile_service)]


@router.get("/interview", summary="Read the interview profile and its practice areas")
async def get_interview_profile(service: ServiceDep) -> InterviewProfileOut:
    return await service.get()


@router.put(
    "/interview",
    summary="Save overall interview readiness",
    description=(
        "Updates only the fields sent. Practice areas are not changed here. `null` clears a field."
    ),
)
async def save_interview_readiness(
    patch: ProfileUpdate, service: ServiceDep
) -> InterviewProfileOut:
    return await service.save_readiness(patch)


@router.put(
    "/interview/areas/{key}",
    summary="Save one practice area",
    description=(
        "Creates the area when this key is new, and leaves every other area alone. "
        "The key is a slug such as `dsa` or `system_design`. The label is the display "
        "name and can change later without changing the key."
    ),
)
async def save_interview_area(
    key: AreaKey, patch: AreaUpdate, service: ServiceDep
) -> InterviewProfileOut:
    return await service.save_area(key, patch)


@router.delete(
    "/interview/areas/{key}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove one practice area",
)
async def delete_interview_area(key: AreaKey, service: ServiceDep) -> Response:
    await service.delete_area(key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
