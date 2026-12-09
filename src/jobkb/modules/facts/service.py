import json
import re
import uuid
from collections.abc import Sequence

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.errors import NotFoundError, UnprocessableError
from jobkb.core.pagination import PageParams
from jobkb.core.security import Principal, Scope
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.facts.models import Fact
from jobkb.modules.facts.repository import FactRepository
from jobkb.modules.facts.schemas import MAX_VALUE_BYTES, SLUG_PATTERN, FactBulkItem

_SLUG = re.compile(SLUG_PATTERN)


def normalize_slug(value: str, what: str) -> str:
    slug = value.strip().lower()
    if not _SLUG.fullmatch(slug):
        raise UnprocessableError(
            f"'{value}' is not a valid {what}. Use lower-case letters, digits, "
            "'_' and '-', starting with a letter or digit (at most 64 characters).",
            code="invalid_identifier",
        )
    return slug


class FactService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self._principal = principal
        self._repo = FactRepository(session)
        self._audit = AuditLog.for_principal(session, principal)

    @property
    def _user_id(self) -> uuid.UUID:
        return self._principal.user_id

    @property
    def reveals_sensitive(self) -> bool:
        """Whether this caller is shown the values of sensitive facts."""
        return self._principal.has(Scope.SENSITIVE)

    # --- reads -----------------------------------------------------------------

    async def list_facts(
        self, params: PageParams, *, category: str | None = None
    ) -> tuple[list[Fact], str | None]:
        """Facts in alphabetical order. Callers must redact sensitive values
        (see ``reveals_sensitive``) before returning them; ``FactOut.from_fact`` does."""
        self._principal.require(Scope.READ)
        if category is not None:
            category = normalize_slug(category, "category")
        facts, next_cursor = await self._repo.search(self._user_id, params, category=category)
        self._record_read(facts, category=category)
        return facts, next_cursor

    async def all_facts(self) -> list[Fact]:
        self._principal.require(Scope.READ)
        facts = await self._repo.all(self._user_id)
        self._record_read(facts, category=None)
        return facts

    async def get(self, category: str, key: str) -> Fact:
        self._principal.require(Scope.READ)
        fact = await self._get(category, key)
        if fact.sensitive:
            # Asking for one sensitive fact by name without the scope is refused
            # outright, rather than answered with a redacted placeholder.
            self._principal.require(Scope.SENSITIVE)
        self._audit.record("fact.read", "fact", f"{fact.category}/{fact.key}")
        return fact

    async def categories(self) -> list[tuple[str, int]]:
        self._principal.require(Scope.READ)
        return await self._repo.categories(self._user_id)

    # --- writes ----------------------------------------------------------------

    async def put(
        self,
        category: str,
        key: str,
        *,
        value: JsonValue,
        sensitive: bool | None = None,
        description: str | None = None,
        description_given: bool = True,
    ) -> tuple[Fact, bool]:
        """Create or replace a fact. Returns the fact and whether it was created."""
        self._principal.require(Scope.WRITE)
        category = normalize_slug(category, "category")
        key = normalize_slug(key, "key")
        self._validate_value(value)

        fact = await self._repo.get(self._user_id, category, key, for_update=True)
        # Changing a sensitive fact, or making a fact sensitive, takes the same
        # privilege as reading one. Otherwise a write-only key could overwrite, or
        # un-flag and thereby expose, data it is not allowed to see.
        if (fact is not None and fact.sensitive) or sensitive:
            self._principal.require(Scope.SENSITIVE)

        created = fact is None
        if fact is None:
            fact = Fact(
                user_id=self._user_id,
                category=category,
                key=key,
                value=value,
                sensitive=bool(sensitive),
                description=(description or "").strip() or None,
            )
            await self._repo.add(fact)
        else:
            fact.value = value
            if sensitive is not None:
                fact.sensitive = sensitive
            if description_given:
                fact.description = (description or "").strip() or None
            await self._repo.flush()

        self._audit.record(
            "fact.create" if created else "fact.update",
            "fact",
            f"{category}/{key}",
            sensitive=fact.sensitive,
        )
        return fact, created

    async def put_many(self, items: Sequence[FactBulkItem]) -> tuple[list[Fact], int]:
        """Upsert several facts atomically. Returns the facts and how many were new."""
        seen: set[tuple[str, str]] = set()
        for item in items:
            identity = (item.category, item.key)
            if identity in seen:
                raise UnprocessableError(
                    f"The fact {item.category}/{item.key} appears more than once in the request.",
                    code="duplicate_fact",
                )
            seen.add(identity)

        facts: list[Fact] = []
        created_count = 0
        for item in items:
            fact, created = await self.put(
                item.category,
                item.key,
                value=item.value,
                sensitive=item.sensitive,
                description=item.description,
                description_given="description" in item.model_fields_set,
            )
            facts.append(fact)
            created_count += created
        return facts, created_count

    async def delete(self, category: str, key: str) -> None:
        self._principal.require(Scope.WRITE)
        fact = await self._get(category, key)
        if fact.sensitive:
            self._principal.require(Scope.SENSITIVE)
        await self._repo.delete(fact)
        self._audit.record("fact.delete", "fact", f"{fact.category}/{fact.key}")

    # --- internals -------------------------------------------------------------

    async def _get(self, category: str, key: str) -> Fact:
        category = normalize_slug(category, "category")
        key = normalize_slug(key, "key")
        fact = await self._repo.get(self._user_id, category, key)
        if fact is None:
            raise NotFoundError(f"Fact {category}/{key} was not found.")
        return fact

    @staticmethod
    def _validate_value(value: JsonValue) -> None:
        size = len(json.dumps(value, ensure_ascii=False).encode())
        if size > MAX_VALUE_BYTES:
            raise UnprocessableError(
                f"The value is {size} bytes; facts are limited to {MAX_VALUE_BYTES} bytes. "
                "Store long content as a document instead.",
                code="value_too_large",
            )

    def _record_read(self, facts: Sequence[Fact], *, category: str | None) -> None:
        if not facts:
            return
        sensitive = sum(1 for fact in facts if fact.sensitive)
        self._audit.record(
            "fact.list",
            "fact",
            category,
            count=len(facts),
            sensitive_count=sensitive,
            sensitive_values_revealed=bool(sensitive) and self.reveals_sensitive,
        )
