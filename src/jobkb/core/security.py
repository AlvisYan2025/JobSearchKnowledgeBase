"""Principals, scopes and API key primitives.

API keys look like ``jkb_<prefix>_<secret>``. The prefix is a public identifier used
to find the key; only a SHA-256 hash of the whole key is stored. A fast hash is the
right choice here because the secret is 256 bits of randomness, not a human password,
so there is nothing for a slow hash to protect against.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from enum import StrEnum

from jobkb.core.errors import ForbiddenError

API_KEY_SCHEME = "jkb"
_PREFIX_BYTES = 6
_SECRET_BYTES = 32


class Scope(StrEnum):
    READ = "read"  # read documents, facts and applications
    WRITE = "write"  # create and change them
    SENSITIVE = "sensitive"  # see and change facts marked sensitive
    ADMIN = "admin"  # manage API keys and read the audit log


ALL_SCOPES: frozenset[Scope] = frozenset(Scope)


@dataclass(frozen=True)
class Principal:
    """Who is making the request: always a user, usually via a specific API key."""

    user_id: uuid.UUID
    api_key_id: uuid.UUID | None
    scopes: frozenset[Scope]

    def has(self, scope: Scope) -> bool:
        return scope in self.scopes

    def require(self, *scopes: Scope) -> None:
        missing = sorted(scope.value for scope in scopes if scope not in self.scopes)
        if missing:
            raise ForbiddenError(
                f"This API key lacks the required scope: {', '.join(missing)}.",
                code="insufficient_scope",
                extensions={"required_scopes": missing},
            )


@dataclass(frozen=True)
class GeneratedApiKey:
    raw: str  # shown to the user exactly once, never stored
    prefix: str
    key_hash: str


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


def generate_api_key() -> GeneratedApiKey:
    prefix = secrets.token_hex(_PREFIX_BYTES)
    raw = f"{API_KEY_SCHEME}_{prefix}_{secrets.token_urlsafe(_SECRET_BYTES)}"
    return GeneratedApiKey(raw=raw, prefix=prefix, key_hash=hash_api_key(raw))


def parse_api_key_prefix(raw_key: str) -> str | None:
    """Return the lookup prefix, or None if the string is not shaped like one of our keys."""
    parts = raw_key.split("_", 2)
    if len(parts) != 3 or parts[0] != API_KEY_SCHEME or not parts[1] or not parts[2]:
        return None
    return parts[1]


def api_key_matches(raw_key: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_api_key(raw_key), stored_hash)
