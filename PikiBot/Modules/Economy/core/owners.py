"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.sql.elements import ColumnElement

from .enums import AccountKind

__all__ = ("owner_of", "owner_present", "owner_values", "owner_where")

_COLUMN = {AccountKind.CITIZEN: "citizen_id", AccountKind.COMPANY: "company_id"}


def owner_values(
    kind: AccountKind | str, owner_id: int, prefix: str = ""
) -> dict[str, int]:
    """Foreign-key columns to populate for an owner (``citizen`` or ``company``)."""
    return {f"{prefix}{_COLUMN[AccountKind(kind)]}": owner_id}


def owner_where(
    model: Any, kind: AccountKind | str, owner_id: int, prefix: str = ""
) -> ColumnElement[bool]:
    return getattr(model, f"{prefix}{_COLUMN[AccountKind(kind)]}") == owner_id


def owner_present(row: Any, prefix: str = "") -> tuple[AccountKind, int]:
    """Return ``(kind, id)`` from a row with ``[prefix]citizen_id`` / ``[prefix]company_id`` foreign keys."""
    cid = getattr(row, f"{prefix}citizen_id")
    return (
        (AccountKind.CITIZEN, cid)
        if cid is not None
        else (AccountKind.COMPANY, getattr(row, f"{prefix}company_id"))
    )


def owner_of(citizen_id: int | None, company_id: int | None) -> tuple[AccountKind, int]:
    """Like :func:`owner_present`, but for standalone values (such as rows returned as tuples)."""
    return (
        (AccountKind.CITIZEN, citizen_id)
        if citizen_id is not None
        else (AccountKind.COMPANY, company_id)  # ty: ignore[invalid-explicit-return]
    )
