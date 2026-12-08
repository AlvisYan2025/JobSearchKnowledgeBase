import uuid

import pytest

from jobkb.core.errors import ForbiddenError
from jobkb.core.security import (
    Principal,
    Scope,
    api_key_matches,
    generate_api_key,
    hash_api_key,
    parse_api_key_prefix,
)


def test_generated_keys_are_unique_and_well_formed() -> None:
    first, second = generate_api_key(), generate_api_key()

    assert first.raw != second.raw
    assert first.prefix != second.prefix
    assert first.raw.startswith(f"jkb_{first.prefix}_")
    assert len(first.raw.split("_", 2)[2]) >= 43  # 32 random bytes, base64url
    assert first.key_hash == hash_api_key(first.raw)
    assert first.raw not in first.key_hash


def test_prefix_is_recovered_even_when_the_secret_contains_underscores() -> None:
    assert parse_api_key_prefix("jkb_abc123_se_cr_et") == "abc123"


@pytest.mark.parametrize(
    "value",
    ["", "jkb", "jkb_", "jkb_abc", "jkb__secret", "jkb_abc_", "sk_abc_secret", "abc_def_ghi"],
)
def test_strings_that_are_not_our_keys_have_no_prefix(value: str) -> None:
    assert parse_api_key_prefix(value) is None


def test_key_matches_only_its_own_hash() -> None:
    key, other = generate_api_key(), generate_api_key()

    assert api_key_matches(key.raw, key.key_hash)
    assert not api_key_matches(key.raw, other.key_hash)
    assert not api_key_matches(key.raw + "x", key.key_hash)


def test_principal_require_passes_when_all_scopes_are_held() -> None:
    principal = Principal(uuid.uuid4(), uuid.uuid4(), frozenset({Scope.READ, Scope.WRITE}))

    principal.require(Scope.READ, Scope.WRITE)
    assert principal.has(Scope.READ)
    assert not principal.has(Scope.ADMIN)


def test_principal_require_names_every_missing_scope() -> None:
    principal = Principal(uuid.uuid4(), None, frozenset({Scope.READ}))

    with pytest.raises(ForbiddenError) as raised:
        principal.require(Scope.READ, Scope.WRITE, Scope.ADMIN)

    assert raised.value.code == "insufficient_scope"
    assert raised.value.extensions == {"required_scopes": ["admin", "write"]}
