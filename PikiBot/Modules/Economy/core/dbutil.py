"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, cast, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from .errors import InvalidInput

__all__ = ("bigsum", "insert_unique")


def bigsum(column: Any) -> ColumnElement[int]:
    """Integer ``SUM``. PostgreSQL returns ``numeric`` for ``sum(bigint)`` (``Decimal`` in asyncpg), so cast it to ``bigint``."""
    return func.coalesce(cast(func.sum(column), BigInteger), 0)


async def insert_unique(session: AsyncSession, obj: Any, message: str) -> None:
    """Run an insert inside a SAVEPOINT: in PostgreSQL, an unhandled unique-constraint violation aborts the whole transaction."""
    try:
        async with session.begin_nested():
            session.add(obj)
            await session.flush()
    except IntegrityError:
        raise InvalidInput(message) from None
