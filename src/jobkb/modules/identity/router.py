import uuid
from datetime import timedelta

from fastapi import APIRouter, Response, status

from jobkb.api.deps import AdminPrincipal, PrincipalDep, SessionDep
from jobkb.core.db import utcnow
from jobkb.modules.identity.schemas import ApiKeyCreate, ApiKeyCreated, ApiKeyOut, MeOut, UserOut
from jobkb.modules.identity.service import IdentityService

router = APIRouter(tags=["identity"])


@router.get("/me", summary="Who am I, and what may this key do?")
async def get_me(session: SessionDep, principal: PrincipalDep) -> MeOut:
    service = IdentityService(session)
    user = await service.get_user(principal.user_id)
    api_key = (
        await service.get_api_key(principal.user_id, principal.api_key_id)
        if principal.api_key_id is not None
        else None
    )
    return MeOut(
        user=UserOut.model_validate(user),
        api_key=ApiKeyOut.model_validate(api_key) if api_key is not None else None,
        scopes=sorted(principal.scopes),
    )


@router.get("/api-keys", summary="List API keys")
async def list_api_keys(session: SessionDep, principal: AdminPrincipal) -> list[ApiKeyOut]:
    keys = await IdentityService(session).list_api_keys(principal.user_id)
    return [ApiKeyOut.model_validate(key) for key in keys]


@router.post(
    "/api-keys",
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key",
    description="The secret is returned once, in this response only.",
)
async def create_api_key(
    payload: ApiKeyCreate, session: SessionDep, principal: AdminPrincipal
) -> ApiKeyCreated:
    expires_at = (
        utcnow() + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )
    api_key, raw_key = await IdentityService(session).create_api_key(
        user_id=principal.user_id,
        name=payload.name,
        scopes=payload.scopes,
        expires_at=expires_at,
        created_by=principal,
    )
    return ApiKeyCreated(**ApiKeyOut.model_validate(api_key).model_dump(), key=raw_key)


@router.delete(
    "/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API key",
    description="Takes effect immediately. Revoking an already revoked key is a no-op.",
)
async def revoke_api_key(
    key_id: uuid.UUID, session: SessionDep, principal: AdminPrincipal
) -> Response:
    await IdentityService(session).revoke_api_key(principal, key_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
