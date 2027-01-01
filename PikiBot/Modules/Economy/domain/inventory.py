"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.enums import AccountKind
from ..core.errors import InsufficientStock, InvalidInput, NotFound
from ..core.i18n import tr
from ..core.models import Good, GoodCategory, Inventory, Sector
from ..core.owners import owner_values, owner_where

__all__ = ("add", "good_ids", "good_row", "listing", "remove")


async def good_ids(session: AsyncSession) -> dict[str, int]:
    return {k: i for k, i in (await session.execute(select(Good.key, Good.id))).all()}


async def good_row(session: AsyncSession, key: str) -> tuple[int, str, str, str, str]:
    """Return ``(id, key, name, category, sector)`` for a catalog good."""
    row = (
        await session.execute(
            select(Good.id, Good.key, Good.name, GoodCategory.key, Sector.key)
            .join(GoodCategory, GoodCategory.id == Good.category_id)
            .join(Sector, Sector.id == Good.sector_id)
            .where(Good.key == key)
        )
    ).first()
    if row is None:
        raise NotFound(
            tr(
                "The good `{key}` does not exist. Check the catalogue with `eco market goods`.",
                key=key,
            )
        )
    return tuple(row)


def _owner(owner_kind: AccountKind | str, owner_id: int, good_id: int) -> list:
    return [owner_where(Inventory, owner_kind, owner_id), Inventory.good_id == good_id]


async def add(
    session: AsyncSession,
    owner_kind: AccountKind | str,
    owner_id: int,
    good_id: int,
    quantity: int,
    total_cost: int = 0,
) -> None:
    """Add stock; ``total_cost`` is used to calculate the weighted average cost."""
    if quantity <= 0:
        raise InvalidInput(tr("The quantity must be positive."))
    stmt = (
        update(Inventory)
        .where(*_owner(owner_kind, owner_id, good_id))
        .values(
            quantity=Inventory.quantity + quantity,
            cost_total=Inventory.cost_total + total_cost,
        )
        .execution_options(synchronize_session=False)
    )
    if (await session.execute(stmt)).rowcount == 0:  # ty: ignore[missing-attribute]
        try:
            async with session.begin_nested():
                session.add(
                    Inventory(
                        **owner_values(owner_kind, owner_id),
                        good_id=good_id,
                        quantity=quantity,
                        cost_total=total_cost,
                    )
                )
                await session.flush()
        except IntegrityError:
            await session.execute(stmt)


async def remove(
    session: AsyncSession,
    owner_kind: AccountKind | str,
    owner_id: int,
    good_id: int,
    quantity: int,
) -> int:
    """Atomically deduct stock and return its weighted average cost."""
    if quantity <= 0:
        raise InvalidInput(tr("The quantity must be positive."))
    row = (
        await session.execute(
            select(Inventory.quantity, Inventory.cost_total).where(
                *_owner(owner_kind, owner_id, good_id)
            )
        )
    ).first()
    if row is None or row[0] < quantity:
        raise InsufficientStock(tr("Not enough stock."))
    cost = row[1] * quantity // row[0]
    res = await session.execute(
        update(Inventory)
        .where(*_owner(owner_kind, owner_id, good_id), Inventory.quantity >= quantity)
        .values(
            quantity=Inventory.quantity - quantity,
            cost_total=Inventory.cost_total - cost,
        )
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise InsufficientStock(tr("Not enough stock."))
    return cost


async def listing(
    session: AsyncSession, owner_kind: AccountKind | str, owner_id: int
) -> list[tuple[str, str, int]]:
    rows = await session.execute(
        select(Good.key, Good.name, Inventory.quantity)
        .join(Good, Good.id == Inventory.good_id)
        .where(owner_where(Inventory, owner_kind, owner_id), Inventory.quantity > 0)
        .order_by(Good.key)
    )
    return [(k, tr(n), q) for k, n, q in rows]
