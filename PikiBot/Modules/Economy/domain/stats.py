"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from typing import TypedDict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core import schemas as sc
from ..core.dbutil import bigsum
from ..core.enums import FraudKind, LedgerEntryKind, LoanStatus, TradeScope
from ..core.errors import InvalidInput
from ..core.i18n import N_, tr
from ..core.ledger import Ledger
from ..core.metrics import (
    find_concentration,
    find_reciprocal,
    gini,
    price_index_step,
    top_share,
    value_added,
)
from ..core.models import (
    Account,
    Citizen,
    Company,
    Country,
    Currency,
    Employment,
    FraudFlag,
    Good,
    Loan,
    ProductionRun,
    Recipe,
    StatSnapshot,
    TradeLog,
)
from . import catalog
from .countries import CountryInfo

__all__ = (
    "RANKINGS",
    "detect_fraud",
    "diagnostics",
    "price_table",
    "ranking",
    "snapshot",
)

LOOKBACK = 30


async def price_table(
    session: AsyncSession, info: CountryInfo, cycle: int
) -> dict[str, int]:
    """Price per good in minor units: volume-weighted average from the latest cycle with sales (up to 30 cycles ago), or its reference price."""
    goods = await catalog.get_goods(session)
    rows = (
        await session.execute(
            select(
                Good.key,
                TradeLog.cycle,
                bigsum(TradeLog.value),
                bigsum(TradeLog.quantity),
            )
            .join(Good, Good.id == TradeLog.good_id)
            .where(
                TradeLog.country_id == info.id,
                TradeLog.cycle <= cycle,
                TradeLog.cycle >= cycle - LOOKBACK,
            )
            .group_by(Good.key, TradeLog.cycle)
        )
    ).all()
    latest: dict[str, tuple[int, int]] = {}
    for key, c, value, qty in rows:
        if qty and (key not in latest or c > latest[key][0]):
            latest[key] = (c, int(value) // int(qty))
    scale = 10**info.decimals
    return {
        key: latest[key][1] if key in latest else int(g.ref_price * scale)
        for key, g in goods.items()
    }


async def snapshot(session: AsyncSession, info: CountryInfo, cycle: int) -> sc.Snapshot:
    """Calculate and store indicators for a closed cycle (value-added GDP, inflation, employment, trade, …)."""
    existing = (
        await session.execute(
            select(StatSnapshot.data).where(
                StatSnapshot.country_id == info.id, StatSnapshot.cycle == cycle
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    prev: sc.Snapshot | None = (
        await session.execute(
            select(StatSnapshot.data)
            .where(StatSnapshot.country_id == info.id, StatSnapshot.cycle < cycle)
            .order_by(StatSnapshot.cycle.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    goods, recipes = (
        await catalog.get_goods(session),
        await catalog.get_recipes(session),
    )
    basket = {k: g.basket_weight for k, g in goods.items() if g.basket_weight > 0}
    prices, prev_prices = (
        await price_table(session, info, cycle),
        await price_table(session, info, cycle - 1),
    )
    step = price_index_step(prices, prev_prices, basket)
    index = Decimal(str(prev.price_index if prev else 100)) * step
    runs = dict(
        (
            await session.execute(
                select(Recipe.key, func.sum(ProductionRun.runs))
                .join(Recipe, Recipe.id == ProductionRun.recipe_id)
                .join(Company, Company.id == ProductionRun.company_id)
                .where(Company.country_id == info.id, ProductionRun.cycle == cycle)
                .group_by(Recipe.key)
            )
        ).all()
    )
    gdp = sum(
        value_added(recipes[k], int(n), prices)  # ty: ignore[invalid-argument-type]
        for k, n in runs.items()
        if k in recipes
    )
    produced = {g for k in runs if k in recipes for g in recipes[k].outputs}
    population = (
        await session.execute(
            select(func.count())
            .select_from(Citizen)
            .where(Citizen.country_id == info.id, Citizen.active.is_(True))
        )
    ).scalar_one()
    employed = (
        await session.execute(
            select(func.count(func.distinct(Employment.citizen_id)))
            .join(Company, Company.id == Employment.company_id)
            .where(Company.country_id == info.id, Employment.active.is_(True))
        )
    ).scalar_one()
    start, end = info.cycle_bounds(cycle)

    async def volume(scope: TradeScope) -> int:
        return int(
            (
                await session.execute(
                    select(bigsum(TradeLog.value)).where(
                        TradeLog.country_id == info.id,
                        TradeLog.cycle == cycle,
                        TradeLog.scope == scope.value,
                    )
                )
            ).scalar_one()
        )

    debt = (
        await session.execute(
            select(bigsum(Loan.outstanding)).where(
                Loan.country_id == info.id,
                Loan.status.in_([LoanStatus.ACTIVE, LoanStatus.DEFAULTED]),
            )
        )
    ).scalar_one()
    data = sc.Snapshot(
        cycle=cycle,
        price_index=float(round(index, 4)),
        inflation_pct=float(round((step - 1) * 100, 4)),
        purchasing_power=float(round(Decimal(10000) / index, 4)),
        gdp=int(gdp),
        gdp_growth_pct=float(round((Decimal(gdp) / Decimal(prev.gdp) - 1) * 100, 4))
        if prev and prev.gdp
        else 0.0,
        population=population,
        employed=employed,
        unemployment_pct=float(
            round((1 - Decimal(employed) / Decimal(population)) * 100, 2)
        )
        if population
        else 0.0,
        productivity=int(gdp // employed) if employed else 0,
        diversity=len(produced),
        supply=await Ledger.supply(session, info.currency_id),
        treasury=await Ledger.balance(session, info.treasury_id),
        debt=int(debt),
        tax_revenue=await Ledger.sum_entries(
            session,
            info.currency_id,
            [LedgerEntryKind.TAX, LedgerEntryKind.TARIFF],
            start,
            end,
            to_account=info.treasury_id,
        ),
        domestic_volume=await volume(TradeScope.DOMESTIC),
        exports=await volume(TradeScope.EXPORT),
        imports=await volume(TradeScope.IMPORT),
    )
    session.add(StatSnapshot(country_id=info.id, cycle=cycle, data=data))
    await session.flush()
    return data


async def latest_snapshot(session: AsyncSession, country_id: int) -> sc.Snapshot | None:
    return (
        await session.execute(
            select(StatSnapshot.data)
            .where(StatSnapshot.country_id == country_id)
            .order_by(StatSnapshot.cycle.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


class Diagnostics(TypedDict):
    citizens: int
    gini: float
    top10_share: float
    money_velocity: float
    supply: int


async def diagnostics(session: AsyncSession, info: CountryInfo) -> Diagnostics:
    """Balance-sheet indicators: inequality, concentration, and money velocity."""
    balances = [
        b
        for (b,) in (
            await session.execute(
                select(Account.balance)
                .join(Citizen, Citizen.id == Account.citizen_id)
                .where(
                    Account.country_id == info.id,
                    Account.kind == "citizen",
                    Citizen.active.is_(True),
                )
            )
        ).all()
    ]
    last = await latest_snapshot(session, info.id)
    supply = await Ledger.supply(session, info.currency_id)
    velocity = (last.domestic_volume / supply) if supply and last else 0.0
    return {
        "citizens": len(balances),
        "gini": float(round(gini(balances), 3)),
        "top10_share": float(round(top_share(balances), 3)),
        "money_velocity": round(velocity, 3),
        "supply": supply,
    }


async def detect_fraud(session: AsyncSession, info: CountryInfo, cycle: int) -> int:
    """Heuristics for circular trading and dependence on a single buyer. They flag activity but do not impose penalties."""
    rows = (
        await session.execute(
            select(
                TradeLog.buyer_account_id, TradeLog.seller_account_id, TradeLog.good_id
            ).where(
                TradeLog.country_id == info.id,
                TradeLog.cycle == cycle,
                TradeLog.scope == TradeScope.DOMESTIC.value,
            )
        )
    ).all()
    rows = [(b, s, g) for b, s, g in rows if b and s]
    pair_counts: Counter[tuple[int, int]] = Counter((b, s) for b, s, _ in rows)
    seller_totals: dict[int, int] = defaultdict(int)
    for (_, s), n in pair_counts.items():
        seller_totals[s] += n
    found: list[tuple[FraudKind, sc.CircularTrade | sc.BuyerConcentration]] = [
        (FraudKind.CIRCULAR_TRADE, sc.CircularTrade(accounts=[a, b], good_id=g))
        for a, b, g in find_reciprocal(rows)
    ] + [
        (
            FraudKind.BUYER_CONCENTRATION,
            sc.BuyerConcentration(buyer=b, seller=s, trades=n),
        )
        for b, s, n in find_concentration(pair_counts, seller_totals)
    ]
    created = 0
    for kind, detail in found:
        dup = (
            await session.execute(
                select(FraudFlag.id).where(
                    FraudFlag.country_id == info.id,
                    FraudFlag.cycle == cycle,
                    FraudFlag.kind == kind.value,
                    FraudFlag.detail == detail,
                )
            )
        ).first()
        if not dup:
            session.add(
                FraudFlag(
                    country_id=info.id, cycle=cycle, kind=kind.value, detail=detail
                )
            )
            created += 1
    await session.flush()
    return created


# metric -> (description, snapshot key, whether higher is better)
RANKINGS: dict[str, tuple[str, str, bool]] = {
    "gdp": (N_("GDP"), "gdp", True),
    "growth": (N_("GDP growth (%)"), "gdp_growth_pct", True),
    "productivity": (N_("Productivity (GDP per employee)"), "productivity", True),
    "stability": (
        N_("Price stability (lower |inflation| is better)"),
        "inflation_pct",
        False,
    ),
    "employment": (N_("Lower unemployment (%)"), "unemployment_pct", False),
    "solvency": (N_("Solvency (treasury − debt)"), "solvency", True),
    "trade": (N_("Cross-border trade volume"), "trade", True),
    "diversity": (N_("Variety of goods produced"), "diversity", True),
}


async def ranking(
    session: AsyncSession, criterion: str, limit: int = 10
) -> list[tuple[str, str, float]]:
    """Rank all countries by a selected metric (there is no single measure of overall success).

    Only public indicators from each country's latest cycle are read; all other country data remains isolated.
    """
    if criterion not in RANKINGS:
        raise InvalidInput(
            tr("Valid ranking metrics: {metrics}", metrics=", ".join(RANKINGS))
        )
    _, key, higher = RANKINGS[criterion]
    latest = (
        select(StatSnapshot.country_id, func.max(StatSnapshot.cycle).label("c"))
        .group_by(StatSnapshot.country_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Country.name, Currency.code, Currency.decimals, StatSnapshot.data)
            .join(Currency, Currency.country_id == Country.id)
            .join(StatSnapshot, StatSnapshot.country_id == Country.id)
            .join(
                latest,
                (latest.c.country_id == StatSnapshot.country_id)
                & (latest.c.c == StatSnapshot.cycle),
            )
        )
    ).all()
    out = []
    for name, code, decimals, st in rows:
        scale = 10**decimals
        if key == "solvency":
            value = float(st.treasury - st.debt) / scale
        elif key == "trade":
            value = float(st.exports + st.imports) / scale
        elif key in ("gdp", "productivity"):
            value = float(getattr(st, key)) / scale
        elif key == "inflation_pct":
            value = abs(float(st.inflation_pct))
        else:
            value = float(getattr(st, key))
        out.append((name, code, value))
    out.sort(key=lambda r: r[2], reverse=higher)
    return out[:limit]
