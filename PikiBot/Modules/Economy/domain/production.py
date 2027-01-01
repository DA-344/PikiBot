"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.enums import PolicyScope
from ..core.errors import InvalidInput, PermissionDenied
from ..core.i18n import tr
from ..core.models import Employment, ProductionRun
from ..core.policy_engine import evaluate
from ..core.policy_store import load_active
from ..core.rules import Rules
from . import catalog, inventory
from .companies import CompanyInfo
from .countries import CountryInfo, unlocked_sectors
from .government import has_license, production_bonus
from .settlement import require_allowed

__all__ = ("max_runs", "produce", "runs_used")


async def runs_used(session: AsyncSession, company_id: int, cycle: int) -> int:
    return (
        await session.execute(
            select(func.coalesce(func.sum(ProductionRun.runs), 0)).where(
                ProductionRun.company_id == company_id, ProductionRun.cycle == cycle
            )
        )
    ).scalar_one()


async def max_runs(
    session: AsyncSession, rules: Rules, info: CountryInfo, company_id: int
) -> int:
    """Production capacity per cycle (decrees): base + additional capacity per active worker + domestic project bonuses."""
    workers = (
        await session.execute(
            select(func.count())
            .select_from(Employment)
            .where(Employment.company_id == company_id, Employment.active.is_(True))
        )
    ).scalar_one()
    return (
        rules["production.base_runs"]
        + rules["production.runs_per_worker"] * workers
        + await production_bonus(session, info.id)
    )


async def produce(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    company: CompanyInfo,
    recipe_key: str,
    runs: int,
) -> str:
    recipe = await catalog.get_recipe(session, recipe_key)
    if not 1 <= runs <= 100:
        raise InvalidInput(tr("The number of runs must be between 1 and 100."))
    if recipe.sector != company.sector:
        sectors = await catalog.get_sectors(session)
        raise PermissionDenied(
            tr(
                "Your company is in the {sector} sector, but this recipe belongs to {other}.",
                sector=sectors[company.sector].name,
                other=sectors[recipe.sector].name,
            )
        )
    if recipe.sector not in await unlocked_sectors(session, info.id):
        raise PermissionDenied(tr("This sector has not been unlocked for the country."))
    cycle = info.cycle_now()
    ev = evaluate(
        await load_active(session, info.id, PolicyScope.ACTIVITY),
        PolicyScope.ACTIVITY,
        {
            "activity": "production",
            "company.sector": company.sector,
            "company.type": company.company_type,
            "company.has_license": await has_license(
                session, company.id, company.sector, cycle
            ),
            "recipe.key": recipe.key,
            "runs": runs,
        },
        cycle=cycle,
    )
    require_allowed(ev)
    cap, used = (
        await max_runs(session, rules, info, company.id),
        await runs_used(session, company.id, cycle),
    )
    if used + runs > cap:
        raise PermissionDenied(
            tr(
                "Cycle production capacity exhausted: {used}/{cap} runs (hire workers, develop infrastructure, or change the decree).",
                used=used,
                cap=cap,
            )
        )
    ids = await inventory.good_ids(session)
    goods = await catalog.get_goods(session)
    cost_in = 0
    for good, qty in recipe.inputs.items():
        cost_in += await inventory.remove(
            session, "company", company.id, ids[good], qty * runs
        )
    units = sum(recipe.outputs.values())
    for good, qty in recipe.outputs.items():
        await inventory.add(
            session,
            "company",
            company.id,
            ids[good],
            qty * runs,
            cost_in * qty // units,
        )
    session.add(
        ProductionRun(
            company_id=company.id, recipe_id=recipe.id, cycle=cycle, runs=runs
        )
    )
    await session.flush()
    outs = ", ".join(f"{q * runs} × {goods[g].name}" for g, q in recipe.outputs.items())
    return tr(
        "You made {goods}. Batches used today: {used} of {total}.",
        goods=outs,
        used=used + runs,
        total=cap,
    )
