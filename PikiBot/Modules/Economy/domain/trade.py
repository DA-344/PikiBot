"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal

import msgspec
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.enums import (
    AccountKind,
    ChargeBearer,
    LedgerEntryKind,
    OfferStatus,
    PolicyScope,
    TradeScope,
)
from ..core.errors import InsufficientFunds, InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import Currency, Good, GoodCategory, Offer, Sector
from ..core.money import from_minor, quantize
from ..core.owners import owner_of
from ..core.policy_engine import Evaluation, evaluate
from ..core.policy_store import load_active
from ..core.rules import Rules
from ..core.rules_store import load_rules
from ..core.settings import EconomySettings
from . import inventory, market
from .countries import CountryInfo, load_country
from .government import project_effect
from .market import Receipt, seller_context, take_from_offer
from .settlement import require_allowed, settle

__all__ = (
    "buy_foreign",
    "check_enabled",
    "clearing_account",
    "convert",
    "deposit_clearing",
    "list_foreign_offers",
    "rate_between",
    "set_reference_rate",
)


def check_enabled(rules: Rules, other_guild: int) -> None:
    """Check country decrees for suspended trade or an embargo on the other country."""
    if not rules["trade.enabled"]:
        raise PermissionDenied(tr("The current decree suspends cross-server trade."))
    if other_guild in rules["trade.embargo"]:
        raise PermissionDenied(
            tr("The current decree imposes a trade embargo on that country.")
        )


async def _ref(session: AsyncSession, currency_id: int) -> Decimal:
    return (
        await session.execute(
            select(Currency.reference_rate).where(Currency.id == currency_id)
        )
    ).scalar_one()


async def rate_between(
    session: AsyncSession, a: CountryInfo, b: CountryInfo
) -> Decimal:
    """Value of one major unit of currency ``a`` expressed in major units of currency ``b``."""
    return (await _ref(session, a.currency_id)) / (await _ref(session, b.currency_id))


def convert(
    amount: int,
    src: CountryInfo,
    dst: CountryInfo,
    rate: Decimal,
    rounding: str = ROUND_CEILING,
) -> int:
    """Convert amounts in minor currency units. Rounding is explicit: the buyer pays the rounded-up amount."""
    return quantize(
        from_minor(amount, src.decimals) * rate * Decimal(10) ** dst.decimals, rounding
    )


async def set_reference_rate(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    new_rate: Decimal,
) -> None:
    """Administered exchange rate: one change per interval, limited to ±``max_fx_change``."""
    if new_rate <= 0:
        raise InvalidInput(tr("The reference value must be positive."))
    cur = (
        await session.execute(
            select(Currency.reference_rate, Currency.rate_updated_at).where(
                Currency.id == info.currency_id
            )
        )
    ).one()
    now = datetime.now(UTC)
    if cur[1] is not None and now - cur[1].replace(tzinfo=UTC) < timedelta(
        seconds=settings.fx_change_interval_seconds
    ):
        raise PermissionDenied(
            tr("The exchange rate was changed recently; try again later.")
        )
    if abs(new_rate - cur[0]) / cur[0] > settings.max_fx_change:
        raise PermissionDenied(
            tr(
                "The maximum exchange-rate change per interval is ±{limit:.1f}%.",
                limit=settings.max_fx_change * 100,
            )
        )
    await session.execute(
        update(Currency)
        .where(Currency.id == info.currency_id)
        .values(reference_rate=new_rate, rate_updated_at=now)
    )


async def clearing_account(session: AsyncSession, info: CountryInfo) -> int:
    return await Ledger.ensure_account(
        session,
        country_id=info.id,
        currency_id=info.currency_id,
        owner_kind=AccountKind.CLEARING,
        owner_id=info.currency_id,
    )


async def deposit_clearing(
    session: AsyncSession, info: CountryInfo, amount: int, actor_id: int, key: str
) -> None:
    """Add treasury funds to the country's clearing house to pay for exports."""
    acc = await clearing_account(session, info)
    await Ledger.post(
        session,
        LedgerEntryKind.DEPOSIT,
        [
            Leg(
                amount,
                LedgerEntryKind.DEPOSIT,
                info.treasury_id,
                acc,
                "clearing",
                info.currency_id,
            )
        ],
        key=key,
        actor_id=actor_id,
    )


async def list_foreign_offers(
    session: AsyncSession, mine: CountryInfo, limit: int = 15
) -> list[tuple[int, str, str, int, int, str]]:
    """List exportable offers from other countries with prices converted to your currency."""
    rows = await session.execute(
        select(
            Offer.id,
            Good.key,
            Good.name,
            Offer.quantity,
            Offer.unit_price,
            Offer.country_id,
        )
        .join(Good, Good.id == Offer.good_id)
        .where(
            Offer.country_id != mine.id,
            Offer.international.is_(True),
            Offer.status == OfferStatus.OPEN,
            Offer.quantity > 0,
        )
        .order_by(Offer.id)
        .limit(limit)
    )
    out = []
    for oid, key, name, qty, price, cid in rows.all():
        seller = await load_country(session, country_id=cid)
        out.append(
            (
                oid,
                key,
                tr(name),
                qty,
                convert(price, seller, mine, await rate_between(session, seller, mine)),
                f"{seller.name} ({seller.fmt(price)})",
            )
        )
    return out


async def buy_foreign(
    session: AsyncSession,
    settings: EconomySettings,
    buyer: CountryInfo,
    buyer_rules: Rules,
    *,
    offer_id: int,
    quantity: int,
    buyer_kind: AccountKind | str,
    buyer_id: int,
    key: str,
    actor_id: int,
) -> Receipt:
    """Import goods in **a single transaction** (all countries share the bot's database).

    The buyer pays in their currency to their country's clearing house (+ duties and logistics costs to the importing treasury).
    The exporting clearing house pays the seller in the seller's currency (− sales and export taxes to the exporting treasury).
    If the seller's clearing house lacks liquidity, the entire transaction is rolled back.
    """
    if quantity <= 0:
        raise InvalidInput(tr("The quantity must be positive."))
    offer = (
        await session.execute(
            select(
                Offer.country_id,
                Offer.seller_citizen_id,
                Offer.seller_company_id,
                Offer.good_id,
                Offer.unit_price,
                Offer.status,
                Offer.international,
            ).where(Offer.id == offer_id)
        )
    ).first()
    if offer is None or OfferStatus(offer[5]) is not OfferStatus.OPEN or not offer[6]:
        raise NotFound(tr("Cross-server offer not found or already closed."))
    if offer[0] == buyer.id:
        raise InvalidInput(tr("This is a domestic offer; use `eco market buy`."))
    seller = await load_country(session, country_id=offer[0])
    seller_rules = await load_rules(session, seller.id)
    check_enabled(buyer_rules, seller.guild_id)
    check_enabled(seller_rules, buyer.guild_id)
    if settings.trade_requires_port:
        for c in (buyer, seller):
            if not await project_effect(session, c.id, "trade_enabled"):
                raise PermissionDenied(
                    tr(
                        "{country} needs a trade port to trade internationally.",
                        country=c.name,
                    )
                )
    _, s_cit, s_comp, good_id, unit_price, _, _ = offer
    seller_kind, seller_id = owner_of(s_cit, s_comp)
    good = (
        await session.execute(
            select(Good.key, Good.name, GoodCategory.key, Sector.key)
            .join(GoodCategory, GoodCategory.id == Good.category_id)
            .join(Sector, Sector.id == Good.sector_id)
            .where(Good.id == good_id)
        )
    ).one()
    cycle_b, cycle_s = buyer.cycle_now(), seller.cycle_now()
    amount_a = unit_price * quantity
    rate = await rate_between(session, seller, buyer)
    cost_b, unit_b = (
        convert(amount_a, seller, buyer, rate),
        convert(unit_price, seller, buyer, rate),
    )

    buyer_acc = await Ledger.find_account(
        session, buyer_kind, buyer_id, buyer.currency_id
    )
    seller_acc = await Ledger.find_account(
        session, seller_kind, seller_id, seller.currency_id
    )
    if buyer_acc is None or seller_acc is None:
        raise NotFound(tr("Buyer or seller account not found."))

    base = {
        "quantity": quantity,
        "good.key": good[0],
        "good.category": good[2],
        "good.sector": good[3],
    }
    sctx = await seller_context(session, seller_kind, seller_id, cycle_s)
    tx_ev = evaluate(
        await load_active(session, seller.id, PolicyScope.TRANSACTION),
        PolicyScope.TRANSACTION,
        {
            **base,
            "amount": amount_a,
            "unit_price": unit_price,
            "buyer.kind": "foreign",
            **sctx,
        },
        cycle=cycle_s,
    )
    ex_ev = evaluate(
        await load_active(session, seller.id, PolicyScope.EXPORT),
        PolicyScope.EXPORT,
        {
            **base,
            "amount": amount_a,
            "unit_price": unit_price,
            "origin.country_id": seller.guild_id,
            "allocatestion.country_id": buyer.guild_id,
            "seller.company_type": sctx["seller.company_type"],
            "seller.has_license": sctx["seller.has_license"],
        },
        cycle=cycle_s,
    )
    im_ev = evaluate(
        await load_active(session, buyer.id, PolicyScope.IMPORT),
        PolicyScope.IMPORT,
        {
            **base,
            "amount": cost_b,
            "unit_price": unit_b,
            "origin.country_id": seller.guild_id,
            "allocatestion.country_id": buyer.guild_id,
            "buyer.kind": buyer_kind,
        },
        cycle=cycle_b,
    )
    for ev in (tx_ev, ex_ev, im_ev):
        require_allowed(ev)
    # For cross-server sales, all charges from the seller's country are deducted from the seller's proceeds.
    seller_ev = Evaluation(
        charges=[
            msgspec.structs.replace(c, borne_by=ChargeBearer.PAYEE)
            for c in (*tx_ev.charges, *ex_ev.charges)
        ],
        applied=[*tx_ev.applied, *ex_ev.applied],
        exempted=[*tx_ev.exempted, *ex_ev.exempted],
    )
    clearing_a, clearing_b = (
        await clearing_account(session, seller),
        await clearing_account(session, buyer),
    )
    cost_basis = await take_from_offer(session, offer_id, quantity)
    try:
        await settle(
            session,
            kind=LedgerEntryKind.FX_IN,
            scope=PolicyScope.IMPORT,
            payer=buyer_acc,
            payee=clearing_b,
            treasury=buyer.treasury_id,
            amount=cost_b,
            ev=im_ev,
            subsidy_to=None,
            key=f"{key}:B",
            actor_id=actor_id,
            ref_type="trade",
            memo=f"import {good[0]}",
        )
        discount = (
            await project_effect(session, buyer.id, "freight_discount")
            * settings.freight_discount_per_project
        )
        freight = quantize(
            Decimal(cost_b)
            * max(buyer_rules["trade.import_freight_rate"] - discount, Decimal(0))
        )
        if freight > 0:
            await Ledger.post(
                session,
                LedgerEntryKind.FREIGHT,
                [
                    Leg(
                        freight,
                        LedgerEntryKind.FREIGHT,
                        buyer_acc,
                        buyer.treasury_id,
                        "trade",
                        None,
                        "logistics cost",
                    )
                ],
                key=f"{key}:F",
                actor_id=actor_id,
            )
        await settle(
            session,
            kind=LedgerEntryKind.SALE,
            scope=PolicyScope.EXPORT,
            payer=clearing_a,
            payee=seller_acc,
            treasury=seller.treasury_id,
            amount=amount_a,
            ev=seller_ev,
            subsidy_to=seller_acc,
            key=f"{key}:A",
            actor_id=actor_id,
            ref_type="export",
            ref_id=offer_id,
            memo=f"export {quantity}× {good[0]}",
        )
    except InsufficientFunds as exc:
        raise InsufficientFunds(
            tr(
                "The buyer has insufficient funds (price + duties + logistics), or the seller country's clearing house lacks liquidity."
            )
        ) from exc
    paid_total = cost_b + im_ev.total("tariff") + freight
    await inventory.add(session, buyer_kind, buyer_id, good_id, quantity, paid_total)
    await market.record_trade(
        session,
        seller.id,
        cycle_s,
        good_id,
        quantity,
        unit_price,
        TradeScope.EXPORT,
        clearing_a,
        seller_acc,
        seller_kind,
        seller_id,
        cost_basis,
    )
    await market.record_trade(
        session,
        buyer.id,
        cycle_b,
        good_id,
        quantity,
        unit_b,
        TradeScope.IMPORT,
        buyer_acc,
        None,
    )
    return Receipt(tr(good[1]), quantity, cost_b, im_ev.explain(buyer.fmt))
