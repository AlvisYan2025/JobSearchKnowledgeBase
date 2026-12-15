import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.errors import NotFoundError, UnprocessableError
from jobkb.core.security import Principal, Scope
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.facts.service import normalize_slug
from jobkb.modules.profile.models import InterviewArea, InterviewProfile
from jobkb.modules.profile.repository import ProfileRepository
from jobkb.modules.profile.schemas import (
    MAX_AREAS,
    AreaUpdate,
    InterviewProfileOut,
    ProfileUpdate,
    Readiness,
)


class ProfileService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self._principal = principal
        self._repo = ProfileRepository(session)
        self._audit = AuditLog.for_principal(session, principal)

    @property
    def _user_id(self) -> uuid.UUID:
        return self._principal.user_id

    async def _load(self) -> InterviewProfileOut:
        profile = await self._repo.get_profile(self._user_id)
        areas = await self._repo.list_areas(self._user_id)
        return InterviewProfileOut.from_parts(profile, areas)

    async def snapshot(self) -> InterviewProfileOut:
        """The profile as stored, without writing an audit event. Used by context."""
        self._principal.require(Scope.READ)
        return await self._load()

    async def get(self) -> InterviewProfileOut:
        result = await self.snapshot()
        self._audit.record("interview.profile.read", "interview_profile", self._user_id)
        return result

    async def save_readiness(self, patch: ProfileUpdate) -> InterviewProfileOut:
        """Update only the person-level fields that were sent."""
        self._principal.require(Scope.WRITE)
        changed = patch.model_fields_set
        if not changed:
            raise UnprocessableError("Send at least one field to update.", code="empty_update")

        await self._repo.lock_user(self._user_id)
        profile = await self._repo.get_profile(self._user_id, for_update=True)
        if profile is None:
            profile = InterviewProfile(user_id=self._user_id, additional={})
            await self._repo.add(profile)
        _apply_profile(profile, patch, changed)
        await self._repo.flush()
        self._audit.record(
            "interview.profile.update",
            "interview_profile",
            self._user_id,
            fields=sorted(changed),
        )
        return await self._load()

    async def save_area(self, key: str, patch: AreaUpdate) -> InterviewProfileOut:
        """Create or update one area and leave every other area as it is."""
        self._principal.require(Scope.WRITE)
        key = normalize_slug(key, "area key")
        changed = patch.model_fields_set

        await self._repo.lock_user(self._user_id)
        area = await self._repo.get_area(self._user_id, key, for_update=True)
        created = area is None
        if area is None:
            count = await self._repo.count_areas(self._user_id)
            if count >= MAX_AREAS:
                raise UnprocessableError(
                    f"A profile can have at most {MAX_AREAS} practice areas.",
                    code="too_many_areas",
                )
            area = InterviewArea(
                user_id=self._user_id,
                key=key,
                label=patch.label or key.replace("_", " ").replace("-", " "),
                practice=[],
                position=patch.position
                if patch.position is not None
                else await self._repo.next_position(self._user_id),
                additional={},
            )
            await self._repo.add(area)
        elif not changed:
            return await self._load()

        _apply_area(area, patch, changed)
        await self._repo.flush()
        self._audit.record(
            "interview.area.update",
            "interview_area",
            area.id,
            key=key,
            created=created,
            fields=sorted(changed),
        )
        return await self._load()

    async def delete_area(self, key: str) -> None:
        self._principal.require(Scope.WRITE)
        key = normalize_slug(key, "area key")
        await self._repo.lock_user(self._user_id)
        area = await self._repo.get_area(self._user_id, key, for_update=True)
        if area is None:
            raise NotFoundError(f"Interview area '{key}' was not found.")
        await self._repo.delete_area(area)
        self._audit.record("interview.area.delete", "interview_area", area.id, key=key)


def _stored(value: Readiness | str | None) -> str | None:
    return value.value if isinstance(value, Readiness) else value


def _apply_profile(profile: InterviewProfile, patch: ProfileUpdate, changed: set[str]) -> None:
    if "readiness" in changed:
        profile.readiness = _stored(patch.readiness)
    if "readiness_summary" in changed:
        profile.readiness_summary = patch.readiness_summary
    if "additional" in changed:
        profile.additional = patch.additional or {}


def _apply_area(area: InterviewArea, patch: AreaUpdate, changed: set[str]) -> None:
    if "label" in changed and patch.label is not None:
        area.label = patch.label
    if "readiness" in changed:
        area.readiness = _stored(patch.readiness)
    for name in ("summary", "strengths", "gaps"):
        if name in changed:
            setattr(area, name, getattr(patch, name))
    if "practice" in changed:
        area.practice = _dump_items(patch.practice)
    if "position" in changed:
        if patch.position is None:
            raise UnprocessableError("position cannot be cleared.", code="invalid_position")
        area.position = patch.position
    if "additional" in changed:
        area.additional = patch.additional or {}


def _dump_items(items: Sequence[BaseModel] | None) -> list[dict[str, Any]]:
    if not items:
        return []
    return [item.model_dump(mode="json", exclude_none=True) for item in items]
