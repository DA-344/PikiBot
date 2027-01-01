"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal

import msgspec
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.enums import (
    AccountKind,
    LedgerEntryKind,
    OfferStatus,
    PolicyScope,
    TradeScope,
)
from ..core.errors import InsufficientStock, InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import (
    CogsEntry,
    Company,
    Good,
    GoodCategory,
    Offer,
    Sector,
    TradeLog,
)
from ..core.money import quantize
from ..core.owners import owner_of, owner_values, owner_where
from ..core.policy_engine import evaluate
from ..core.policy_store import load_active
from ..core.rules import Rules
from . import inventory
from .countries import CountryInfo
from .government import has_license
from .settlement import require_allowed, settle

__all__ = (
    "OfferView",
    "Receipt",
    "buy",
    "cancel_offer",
    "create_offer",
    "list_offers",
    "owner_citizen",
    "record_trade",
    "release_to_inventory",
    "restore_offer",
    "seller_context",
    "take_from_offer",
)


class OfferView(msgspec.Struct, frozen=True):
    id: int
    good_key: str
    good_name: str
    quantity: int
    unit_price: int
    seller_kind: AccountKind
    seller_id: int
    international: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "seller_kind", AccountKind(self.seller_kind))


class Receipt(msgspec.Struct, frozen=True):
    good_name: str
    quantity: int
    amount: int
    explanation: str


async def owner_citizen(
    session: AsyncSession, kind: AccountKind | str, owner_id: int
) -> int | None:
    """Return the citizen who owns a seller or buyer, if any (to prevent self-trading)."""
    if AccountKind(kind) is AccountKind.CITIZEN:
        return owner_id
    return (
        await session.execute(
            select(Company.owner_citizen_id).where(Company.id == owner_id)
        )
    ).scalar_one_or_none()


async def create_offer(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    *,
    seller_kind: AccountKind | str,
    seller_id: int,
    seller_account: int,
    good_key: str,
    quantity: int,
    unit_price: int,
    international: bool,
    key: str,
) -> int:
    if quantity <= 0 or unit_price <= 0:
        raise InvalidInput(tr("Quantity and price must be positive."))
    if international and not rules["trade.enabled"]:
        raise PermissionDenied(tr("The current decree suspends cross-server trade."))
    open_n = (
        await session.execute(
            select(func.count())
            .select_from(Offer)
            .where(
                owner_where(Offer, seller_kind, seller_id, "seller_"),
                Offer.status == OfferStatus.OPEN,
                Offer.quantity > 0,
            )
        )
    ).scalar_one()
    if open_n >= rules["market.max_offers_per_seller"]:
        raise PermissionDenied(
            tr(
                "Current decree: maximum {limit} offers open per seller.",
                limit=rules["market.max_offers_per_seller"],
            )
        )
    good_id = (await inventory.good_row(session, good_key))[0]
    fee = quantize(Decimal(unit_price * quantity) * rules["market.listing_fee_rate"])
    if fee > 0:
        await Ledger.post(
            session,
            LedgerEntryKind.FEE,
            [
                Leg(
                    fee,
                    LedgerEntryKind.FEE,
                    seller_account,
                    info.treasury_id,
                    "offer",
                    None,
                    "listing fee",
                )
            ],
            key=f"{key}:fee",
        )
    cost = await inventory.remove(
        session, seller_kind, seller_id, good_id, quantity
    )  # custodia
    offer = Offer(
        country_id=info.id,
        **owner_values(seller_kind, seller_id, "seller_"),
        good_id=good_id,
        quantity=quantity,
        cost_total=cost,
        unit_price=unit_price,
        international=international,
    )
    session.add(offer)
    await session.flush()
    return offer.id


async def release_to_inventory(
    session: AsyncSession, offer_id: int, quantity: int
) -> None:
    """Return ``quantity`` units held in escrow for an offer to its seller, with their average cost."""
    row = (
        await session.execute(
            select(
                Offer.seller_citizen_id,
                Offer.seller_company_id,
                Offer.good_id,
                Offer.quantity,
                Offer.cost_total,
            ).where(Offer.id == offer_id)
        )
    ).one()
    cost = row[4] * quantity // row[3] if row[3] else 0
    kind, oid = owner_of(row[0], row[1])
    await inventory.add(session, kind, oid, row[2], quantity, cost)


async def restore_offer(
    session: AsyncSession, offer_id: int, quantity: int, cost: int
) -> None:
    """Reverse a reservation when a cross-server settlement fails."""
    await session.execute(
        update(Offer)
        .where(Offer.id == offer_id)
        .values(
            quantity=Offer.quantity + quantity,
            cost_total=Offer.cost_total + cost,
            status=OfferStatus.OPEN.value,
        )
        .execution_options(synchronize_session=False)
    )


async def cancel_offer(
    session: AsyncSession, offer_id: int, seller_kind: AccountKind | str, seller_id: int
) -> int:
    row = (
        await session.execute(
            select(Offer.quantity, Offer.good_id, Offer.cost_total).where(
                Offer.id == offer_id,
                owner_where(Offer, seller_kind, seller_id, "seller_"),
                Offer.status == OfferStatus.OPEN,
            )
        )
    ).first()
    if row is None:
        raise NotFound(tr("Offer not found, already closed, or owned by someone else."))
    res = await session.execute(
        update(Offer)
        .where(Offer.id == offer_id, Offer.status == OfferStatus.OPEN)
        .values(status=OfferStatus.CANCELLED.value, quantity=0, cost_total=0)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise NotFound(tr("The offer has already been modified."))
    if row[0] > 0:
        await inventory.add(session, seller_kind, seller_id, row[1], row[0], row[2])
    return row[0]


async def list_offers(
    session: AsyncSession, country_id: int, good_key: str | None = None, limit: int = 15
) -> list[OfferView]:
    stmt = (
        select(
            Offer.id,
            Good.key,
            Good.name,
            Offer.quantity,
            Offer.unit_price,
            Offer.seller_citizen_id,
            Offer.seller_company_id,
            Offer.international,
        )
        .join(Good, Good.id == Offer.good_id)
        .where(
            Offer.country_id == country_id,
            Offer.status == OfferStatus.OPEN,
            Offer.quantity > 0,
        )
        .order_by(Offer.unit_price, Offer.id)
        .limit(limit)
    )
    if good_key:
        stmt = stmt.where(Good.key == good_key)
    out = []
    for oid, gk, gn, qty, price, cit, comp, intl in (await session.execute(stmt)).all():
        kind, owner = owner_of(cit, comp)
        out.append(OfferView(oid, gk, tr(gn), qty, price, kind, owner, intl))
    return out


async def take_from_offer(session: AsyncSession, offer_id: int, quantity: int) -> int:
    """Atomically deduct units from an offer, closing it when empty; return their average cost."""
    row = (
        await session.execute(
            select(Offer.quantity, Offer.cost_total).where(
                Offer.id == offer_id, Offer.status == OfferStatus.OPEN
            )
        )
    ).first()
    if row is None or row[0] < quantity:
        raise InsufficientStock(tr("The offer does not have that quantity available."))
    cost = row[1] * quantity // row[0]
    res = await session.execute(
        update(Offer)
        .where(
            Offer.id == offer_id,
            Offer.status == OfferStatus.OPEN,
            Offer.quantity >= quantity,
        )
        .values(quantity=Offer.quantity - quantity, cost_total=Offer.cost_total - cost)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise InsufficientStock(tr("The offer does not have that quantity available."))
    await session.execute(
        update(Offer)
        .where(Offer.id == offer_id, Offer.quantity == 0)
        .values(status=OfferStatus.CLOSED.value)
    )
    return cost


async def seller_context(
    session: AsyncSession, kind: str, seller_id: int, cycle: int
) -> dict[str, object]:
    kind = AccountKind(kind)
    if kind is AccountKind.COMPANY:
        row = (
            await session.execute(
                select(Company.company_type, Sector.key)
                .join(Sector, Sector.id == Company.sector_id)
                .where(Company.id == seller_id)
            )
        ).first()
        ctype, sector = (row[0], row[1]) if row else ("private", "")
        return {
            "seller.kind": kind,
            "seller.company_type": ctype,
            "seller.has_license": await has_license(session, seller_id, sector, cycle),
        }
    return {
        "seller.kind": kind,
        "seller.company_type": "private",
        "seller.has_license": False,
    }


async def record_trade(
    session: AsyncSession,
    country_id: int,
    cycle: int,
    good_id: int,
    quantity: int,
    unit_price: int,
    scope: TradeScope | str,
    buyer_account: int | None,
    seller_account: int | None,
    seller_kind: AccountKind | str | None = None,
    seller_id: int | None = None,
    cogs: int = 0,
) -> None:
    """Record the transaction for price indices, GDP, and fraud detection, along with the cost of goods sold."""
    scope = TradeScope(scope)
    session.add(
        TradeLog(
            country_id=country_id,
            cycle=cycle,
            good_id=good_id,
            quantity=quantity,
            unit_price=unit_price,
            value=quantity * unit_price,
            scope=scope.value,
            buyer_account_id=buyer_account,
            seller_account_id=seller_account,
        )
    )
    if (
        seller_kind is not None
        and AccountKind(seller_kind) is AccountKind.COMPANY
        and seller_id
        and cogs > 0
    ):
        session.add(CogsEntry(company_id=seller_id, cycle=cycle, amount=cogs))
    await session.flush()


async def buy(
    session: AsyncSession,
    info: CountryInfo,
    *,
    offer_id: int,
    quantity: int,
    buyer_kind: AccountKind | str,
    buyer_id: int,
    key: str,
    actor_id: int,
) -> Receipt:
    """Complete a domestic purchase, applying ``transaction`` policies and settling it as one operation."""
    if quantity <= 0:
        raise InvalidInput(tr("The quantity must be positive."))
    offer = (
        await session.execute(
            select(
                Offer.seller_citizen_id,
                Offer.seller_company_id,
                Offer.good_id,
                Offer.unit_price,
                Offer.status,
                Offer.country_id,
            ).where(Offer.id == offer_id)
        )
    ).first()
    if offer is None or OfferStatus(offer[4]) is not OfferStatus.OPEN:
        raise NotFound(tr("Offer not found or already closed."))
    seller_cit, seller_comp, good_id, unit_price, _, offer_country = offer
    seller_kind, seller_id = owner_of(seller_cit, seller_comp)
    if offer_country != info.id:
        raise PermissionDenied(
            tr("That offer belongs to another country; use `eco trade buy`.")
        )
    if (seller_kind, seller_id) == (buyer_kind, buyer_id):
        raise InvalidInput(tr("You cannot buy your own offer."))
    so, bo = (
        await owner_citizen(session, seller_kind, seller_id),
        await owner_citizen(session, buyer_kind, buyer_id),
    )
    if so is not None and so == bo:
        raise InvalidInput(
            tr("Self-trading between accounts owned by the same person is not allowed.")
        )
    good = (
        await session.execute(
            select(Good.key, Good.name, GoodCategory.key, Sector.key)
            .join(GoodCategory, GoodCategory.id == Good.category_id)
            .join(Sector, Sector.id == Good.sector_id)
            .where(Good.id == good_id)
        )
    ).one()
    cycle = info.cycle_now()
    amount = unit_price * quantity
    payer = await Ledger.find_account(session, buyer_kind, buyer_id, info.currency_id)
    payee = await Ledger.find_account(session, seller_kind, seller_id, info.currency_id)
    if payer is None or payee is None:
        raise NotFound(tr("Buyer or seller account not found."))
    ctx = {
        "amount": amount,
        "quantity": quantity,
        "unit_price": unit_price,
        "good.key": good[0],
        "good.category": good[2],
        "good.sector": good[3],
        "buyer.kind": buyer_kind,
        **await seller_context(session, seller_kind, seller_id, cycle),
    }
    ev = evaluate(
        await load_active(session, info.id, PolicyScope.TRANSACTION),
        PolicyScope.TRANSACTION,
        ctx,
        cycle=cycle,
    )
    require_allowed(ev)
    cost = await take_from_offer(session, offer_id, quantity)
    await settle(
        session,
        kind=LedgerEntryKind.SALE,
        scope=PolicyScope.TRANSACTION,
        payer=payer,
        payee=payee,
        treasury=info.treasury_id,
        amount=amount,
        ev=ev,
        subsidy_to=payee,
        key=key,
        actor_id=actor_id,
        ref_type="offer",
        ref_id=offer_id,
        memo=f"{quantity}× {good[0]}",
    )
    paid = amount + ev.total("tax", "payer")
    await inventory.add(session, buyer_kind, buyer_id, good_id, quantity, paid)
    await record_trade(
        session,
        info.id,
        cycle,
        good_id,
        quantity,
        unit_price,
        TradeScope.DOMESTIC,
        payer,
        payee,
        seller_kind,
        seller_id,
        cost,
    )
    return Receipt(tr(good[1]), quantity, amount, ev.explain(info.fmt))
