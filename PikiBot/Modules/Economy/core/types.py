"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import msgspec
from sqlalchemy import JSON, BigInteger, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine

__all__ = ("ID", "MsgspecJSON")

# 64-bit auto-incrementing primary key (BIGSERIAL in PostgreSQL/asyncpg; INTEGER in SQLite for tests).
ID = BigInteger().with_variant(Integer(), "sqlite")


class MsgspecJSON(TypeDecorator[Any]):
    """Typed JSON(B) column using ``msgspec``.

    On write, convert the ``Struct`` (or union) to native types (``Decimal`` becomes an exact string); on read,
    validate and reconstruct its type. The rest of the code uses typed objects rather than unstructured dictionaries.
    """

    impl = JSON
    cache_ok = True

    def __init__(self, type_: Any) -> None:
        super().__init__()
        self.type_ = type_

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        return dialect.type_descriptor(
            JSONB(none_as_null=True)
            if dialect.name == "postgresql"
            else JSON(none_as_null=True)
        )

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        validated = msgspec.convert(value, self.type_)
        return msgspec.to_builtins(validated)

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        return None if value is None else msgspec.convert(value, self.type_)
