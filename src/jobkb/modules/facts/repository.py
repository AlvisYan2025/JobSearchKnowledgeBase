import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.pagination import PageParams, SortKey, paginate
from jobkb.modules.facts.models import Fact


class FactRepository:
    """Every query is filtered by ``user_id``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, user_id: uuid.UUID, category: str, key: str, *, for_update: bool = False
    ) -> Fact | None:
        statement = select(Fact).where(
            Fact.user_id == user_id, Fact.category == category, Fact.key == key
        )
        if for_update:
            statement = statement.with_for_update()
        result: Fact | None = await self._session.scalar(statement)
        return result

    async def search(
        self, user_id: uuid.UUID, params: PageParams, *, category: str | None = None
    ) -> tuple[list[Fact], str | None]:
        statement = select(Fact).where(Fact.user_id == user_id)
        if category is not None:
            statement = statement.where(Fact.category == category)
        # Alphabetical by category then key: facts read naturally as a grouped list.
        return await paginate(
            self._session,
            statement,
            keys=[SortKey(Fact.category, str), SortKey(Fact.key, str)],
            params=params,
            descending=False,
        )

    async def all(self, user_id: uuid.UUID) -> list[Fact]:
        result = await self._session.scalars(
            select(Fact).where(Fact.user_id == user_id).order_by(Fact.category, Fact.key)
        )
        return list(result.all())

    async def categories(self, user_id: uuid.UUID) -> list[tuple[str, int]]:
        result = await self._session.execute(
            select(Fact.category, func.count())
            .where(Fact.user_id == user_id)
            .group_by(Fact.category)
            .order_by(Fact.category)
        )
        return [(category, count) for category, count in result.all()]

    async def add(self, fact: Fact) -> None:
        self._session.add(fact)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()

    async def delete(self, fact: Fact) -> None:
        await self._session.delete(fact)
        await self._session.flush()
