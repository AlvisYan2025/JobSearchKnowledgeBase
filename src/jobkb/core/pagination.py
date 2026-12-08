"""Cursor (keyset) pagination.

List endpoints return ``{"items": [...], "next_cursor": "..."}``. Pass ``next_cursor``
back as ``?cursor=`` to get the following page; ``null`` means there are no more.
Unlike offset pagination this stays fast on deep pages and does not skip or repeat
rows when data changes between requests.
"""

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from jobkb.core.errors import UnprocessableError

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


@dataclass(frozen=True)
class PageParams:
    limit: int = DEFAULT_PAGE_SIZE
    cursor: str | None = None


def page_params(
    limit: Annotated[
        int, Query(ge=1, le=MAX_PAGE_SIZE, description="Maximum number of items to return.")
    ] = DEFAULT_PAGE_SIZE,
    cursor: Annotated[
        str | None,
        Query(max_length=1024, description="`next_cursor` from the previous page."),
    ] = None,
) -> PageParams:
    return PageParams(limit=limit, cursor=cursor)


@dataclass(frozen=True)
class SortKey:
    """One column of the ordering, plus how to read its value back out of a cursor."""

    column: InstrumentedAttribute[Any]
    parse: Callable[[Any], Any] = lambda value: value


def created_at_key(column: InstrumentedAttribute[datetime]) -> SortKey:
    return SortKey(column, datetime.fromisoformat)


def id_key(column: InstrumentedAttribute[uuid.UUID]) -> SortKey:
    return SortKey(column, uuid.UUID)


def _to_json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def encode_cursor(values: Sequence[Any]) -> str:
    raw = json.dumps([_to_json(value) for value in values], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, keys: Sequence[SortKey]) -> tuple[Any, ...]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if not isinstance(values, list) or len(values) != len(keys):
            raise ValueError("unexpected cursor shape")
        return tuple(key.parse(value) for key, value in zip(keys, values, strict=True))
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise UnprocessableError(
            "The cursor is not valid. Use the next_cursor value exactly as returned.",
            code="invalid_cursor",
        ) from exc


async def paginate[T](
    session: AsyncSession,
    statement: Select[T],
    *,
    keys: Sequence[SortKey],
    params: PageParams,
    descending: bool = True,
) -> tuple[list[T], str | None]:
    """Run ``statement`` ordered by ``keys`` and return one page plus the next cursor.

    ``keys`` must together be unique per row (end with the primary key) so that the
    ordering is total and no row can fall between two pages.
    """
    columns = [key.column for key in keys]

    if params.cursor is not None:
        position = decode_cursor(params.cursor, keys)
        row_value = tuple_(*columns)
        statement = statement.where(row_value < position if descending else row_value > position)

    statement = statement.order_by(
        *(column.desc() if descending else column.asc() for column in columns)
    ).limit(params.limit + 1)  # one extra row tells us whether another page exists

    rows = list((await session.scalars(statement)).all())
    if len(rows) <= params.limit:
        return rows, None

    rows = rows[: params.limit]
    last = rows[-1]
    return rows, encode_cursor([getattr(last, column.key) for column in columns])
