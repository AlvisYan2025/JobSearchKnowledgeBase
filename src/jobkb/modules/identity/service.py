import logging
import re
import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.db import utcnow
from jobkb.core.errors import ConflictError, NotFoundError, UnauthorizedError, UnprocessableError
from jobkb.core.security import (
    Principal,
    Scope,
    api_key_matches,
    generate_api_key,
    parse_api_key_prefix,
)
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.identity.models import ApiKey, User
from jobkb.modules.identity.repository import IdentityRepository

logger = logging.getLogger(__name__)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Compared against when no key matches the prefix, so that a lookup miss and a
# wrong secret take the same code path.
_NO_SUCH_KEY_HASH = "0" * 64


class IdentityService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = IdentityRepository(session)

    # --- users ---------------------------------------------------------------

    async def create_user(self, *, email: str, display_name: str) -> User:
        email = email.strip().lower()
        if not _EMAIL_PATTERN.fullmatch(email):
            raise UnprocessableError(f"'{email}' is not a valid email address.")
        if await self._repo.get_user_by_email(email) is not None:
            raise ConflictError(f"A user with email {email} already exists.", code="user_exists")

        user = User(email=email, display_name=display_name.strip())
        await self._repo.add_user(user)
        AuditLog(self._session, user_id=user.id).record("user.create", "user", user.id)
        return user

    async def get_user(self, user_id: uuid.UUID) -> User:
        user = await self._repo.get_user(user_id)
        if user is None:
            raise NotFoundError("User was not found.")
        return user

    async def get_user_by_email(self, email: str) -> User | None:
        return await self._repo.get_user_by_email(email.strip().lower())

    # --- API keys ------------------------------------------------------------

    async def create_api_key(
        self,
        *,
        user_id: uuid.UUID,
        name: str,
        scopes: Collection[Scope],
        expires_at: datetime | None = None,
        created_by: Principal | None = None,
    ) -> tuple[ApiKey, str]:
        """Create a key and return it with its secret. The secret cannot be recovered later."""
        if not scopes:
            raise UnprocessableError("An API key needs at least one scope.")

        generated = generate_api_key()
        api_key = ApiKey(
            user_id=user_id,
            name=name.strip(),
            prefix=generated.prefix,
            key_hash=generated.key_hash,
            scopes=sorted({scope.value for scope in scopes}),
            expires_at=expires_at,
        )
        await self._repo.add_api_key(api_key)

        AuditLog(
            self._session,
            user_id=user_id,
            api_key_id=created_by.api_key_id if created_by else None,
        ).record("api_key.create", "api_key", api_key.id, name=api_key.name, scopes=api_key.scopes)
        return api_key, generated.raw

    async def list_api_keys(self, user_id: uuid.UUID) -> list[ApiKey]:
        return await self._repo.list_api_keys(user_id)

    async def get_api_key(self, user_id: uuid.UUID, key_id: uuid.UUID) -> ApiKey:
        api_key = await self._repo.get_api_key(user_id, key_id)
        if api_key is None:
            raise NotFoundError(f"API key {key_id} was not found.")
        return api_key

    async def revoke_api_key(self, principal: Principal, key_id: uuid.UUID) -> ApiKey:
        api_key = await self.get_api_key(principal.user_id, key_id)
        if api_key.revoked_at is None:
            api_key.revoked_at = utcnow()
            AuditLog.for_principal(self._session, principal).record(
                "api_key.revoke", "api_key", api_key.id, name=api_key.name
            )
        return api_key

    # --- authentication ------------------------------------------------------

    async def authenticate(self, raw_key: str) -> Principal:
        invalid = UnauthorizedError("The API key is not valid.", code="invalid_api_key")

        prefix = parse_api_key_prefix(raw_key)
        if prefix is None:
            raise invalid

        api_key = await self._repo.get_api_key_by_prefix(prefix)
        stored_hash = api_key.key_hash if api_key is not None else _NO_SUCH_KEY_HASH
        if not api_key_matches(raw_key, stored_hash) or api_key is None:
            raise invalid

        now = utcnow()
        if not api_key.is_active(now):
            # The caller proved possession of the key, so it is safe to say why it fails.
            reason = "revoked" if api_key.revoked_at is not None else "expired"
            raise UnauthorizedError(f"The API key has been {reason}.", code=f"api_key_{reason}")

        await self._repo.touch_api_key(api_key.id, now)
        return Principal(
            user_id=api_key.user_id,
            api_key_id=api_key.id,
            scopes=frozenset(Scope(scope) for scope in api_key.scopes),
        )
