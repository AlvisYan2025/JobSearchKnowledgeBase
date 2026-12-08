import uuid
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.modules.identity.models import ApiKey, User

# last_used_at is informational, so it is refreshed at most this often per key
# rather than turning every authenticated request into a row update.
_LAST_USED_RESOLUTION = timedelta(minutes=1)


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_user_by_email(self, email: str) -> User | None:
        result: User | None = await self._session.scalar(select(User).where(User.email == email))
        return result

    async def add_user(self, user: User) -> None:
        self._session.add(user)
        await self._session.flush()

    async def add_api_key(self, api_key: ApiKey) -> None:
        self._session.add(api_key)
        await self._session.flush()

    async def get_api_key_by_prefix(self, prefix: str) -> ApiKey | None:
        result: ApiKey | None = await self._session.scalar(
            select(ApiKey).where(ApiKey.prefix == prefix)
        )
        return result

    async def get_api_key(self, user_id: uuid.UUID, key_id: uuid.UUID) -> ApiKey | None:
        result: ApiKey | None = await self._session.scalar(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user_id)
        )
        return result

    async def list_api_keys(self, user_id: uuid.UUID) -> list[ApiKey]:
        result = await self._session.scalars(
            select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at, ApiKey.id)
        )
        return list(result.all())

    async def touch_api_key(self, key_id: uuid.UUID, now: datetime) -> None:
        await self._session.execute(
            update(ApiKey)
            .where(
                ApiKey.id == key_id,
                or_(
                    ApiKey.last_used_at.is_(None),
                    ApiKey.last_used_at < now - _LAST_USED_RESOLUTION,
                ),
            )
            .values(last_used_at=now)
            .execution_options(synchronize_session=False)
        )
