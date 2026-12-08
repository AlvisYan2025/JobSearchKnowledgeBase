import uuid
from datetime import UTC, datetime

import pytest

from jobkb.core.errors import UnprocessableError
from jobkb.core.pagination import SortKey, decode_cursor, encode_cursor
from jobkb.modules.audit.models import AuditEvent

KEYS = [
    SortKey(AuditEvent.created_at, datetime.fromisoformat),
    SortKey(AuditEvent.id, uuid.UUID),
]


def test_cursor_round_trips_typed_values() -> None:
    position = (datetime(2026, 12, 8, 18, 30, 15, 123456, tzinfo=UTC), uuid.uuid7())

    cursor = encode_cursor(position)

    assert decode_cursor(cursor, KEYS) == position


def test_cursor_is_url_safe() -> None:
    cursor = encode_cursor((datetime(2026, 1, 1, tzinfo=UTC), uuid.uuid7()))

    assert cursor.isascii()
    assert not set(cursor) & set("+/= ")


@pytest.mark.parametrize(
    "cursor",
    [
        "not-a-cursor",
        "",
        "%%%",
        encode_cursor(["only-one-value"]),
        encode_cursor(["not-a-date", str(uuid.uuid4())]),
        encode_cursor(["2026-01-01T00:00:00+00:00", "not-a-uuid"]),
        encode_cursor([1, 2]),
    ],
)
def test_tampered_or_foreign_cursors_are_rejected_cleanly(cursor: str) -> None:
    with pytest.raises(UnprocessableError) as raised:
        decode_cursor(cursor, KEYS)

    assert raised.value.code == "invalid_cursor"
