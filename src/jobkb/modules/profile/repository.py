import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.modules.identity.models import User
from jobkb.modules.profile.models import InterviewArea, InterviewProfile


class ProfileRepository:
    """Every query is filtered by ``user_id``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_user(self, user_id: uuid.UUID) -> None:
        """Serialize profile writes, including inserts whose target row is absent."""
        await self._session.scalar(select(User.id).where(User.id == user_id).with_for_update())

    async def get_profile(
        self, user_id: uuid.UUID, *, for_update: bool = False
    ) -> InterviewProfile | None:
        statement = select(InterviewProfile).where(InterviewProfile.user_id == user_id)
        if for_update:
            statement = statement.with_for_update()
        result: InterviewProfile | None = await self._session.scalar(statement)
        return result

    async def list_areas(self, user_id: uuid.UUID) -> list[InterviewArea]:
        result = await self._session.scalars(
            select(InterviewArea)
            .where(InterviewArea.user_id == user_id)
            .order_by(InterviewArea.position, InterviewArea.key)
        )
        return list(result.all())

    async def get_area(
        self, user_id: uuid.UUID, key: str, *, for_update: bool = False
    ) -> InterviewArea | None:
        statement = select(InterviewArea).where(
            InterviewArea.user_id == user_id, InterviewArea.key == key
        )
        if for_update:
            statement = statement.with_for_update()
        result: InterviewArea | None = await self._session.scalar(statement)
        return result

    async def count_areas(self, user_id: uuid.UUID) -> int:
        result = await self._session.scalar(
            select(func.count()).select_from(InterviewArea).where(InterviewArea.user_id == user_id)
        )
        return int(result or 0)

    async def next_position(self, user_id: uuid.UUID) -> int:
        result = await self._session.scalar(
            select(func.max(InterviewArea.position)).where(InterviewArea.user_id == user_id)
        )
        return 0 if result is None else int(result) + 1

    async def add(self, row: InterviewProfile | InterviewArea) -> None:
        self._session.add(row)
        await self._session.flush()

    async def delete_area(self, area: InterviewArea) -> None:
        await self._session.delete(area)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()
