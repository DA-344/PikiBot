"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import msgspec
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core import catalog as seed
from ..core.errors import NotFound
from ..core.i18n import tr
from ..core.models import (
    Good,
    GoodCategory,
    MilestoneType,
    ProjectType,
    Recipe,
    RecipeItem,
    Sector,
    SectorRequirement,
)

__all__ = (
    "GoodData",
    "MilestoneData",
    "ProjectData",
    "RecipeData",
    "SectorData",
    "get_goods",
    "get_milestones",
    "get_project",
    "get_projects",
    "get_recipe",
    "get_recipes",
    "get_sector",
    "get_sectors",
    "seed_catalog",
)


class SectorData(msgspec.Struct, frozen=True):
    id: int
    key: str
    name: str
    cost_points: int
    starter: bool
    requires: tuple[str, ...] = ()


class GoodData(msgspec.Struct, frozen=True):
    id: int
    key: str
    name: str
    category: str
    sector: str
    ref_price: Decimal
    basket_weight: int


class RecipeData(msgspec.Struct, frozen=True):
    id: int
    key: str
    name: str
    sector_id: int
    sector: str
    inputs: dict[str, int] = msgspec.field(default_factory=dict)
    outputs: dict[str, int] = msgspec.field(default_factory=dict)


class ProjectData(msgspec.Struct, frozen=True):
    id: int
    key: str
    name: str
    cost_major: int
    cost_points: int
    duration_cycles: int
    production_bonus: int
    freight_discount: int
    trade_enabled: bool


class MilestoneData(msgspec.Struct, frozen=True):
    id: int
    key: str
    name: str
    points: int
    threshold: int


async def seed_catalog(session: AsyncSession) -> None:
    """Insert missing entries from the initial catalog without overwriting existing rows or database edits."""

    async def keys(model: Any) -> dict[str, int]:
        return {
            k: i for k, i in (await session.execute(select(model.key, model.id))).all()
        }

    cats = await keys(GoodCategory)
    for key, name in seed.CATEGORIES.items():
        if key not in cats:
            session.add(GoodCategory(key=key, name=name))
    sectors = await keys(Sector)
    for s in seed.SECTORS.values():
        if s.key not in sectors:
            session.add(
                Sector(
                    key=s.key, name=s.name, cost_points=s.cost_points, starter=s.starter
                )
            )
    await session.flush()
    cats, sectors = await keys(GoodCategory), await keys(Sector)
    have_req = {
        (a, b)
        for a, b in (
            await session.execute(
                select(SectorRequirement.sector_id, SectorRequirement.requires_id)
            )
        ).all()
    }
    for s in seed.SECTORS.values():
        for r in s.requires:
            if (sectors[s.key], sectors[r]) not in have_req:
                session.add(
                    SectorRequirement(sector_id=sectors[s.key], requires_id=sectors[r])
                )
    goods = await keys(Good)
    for g in seed.GOODS.values():
        if g.key not in goods:
            session.add(
                Good(
                    key=g.key,
                    name=g.name,
                    category_id=cats[g.category],
                    sector_id=sectors[g.sector],
                    ref_price=Decimal(seed.REF_PRICES.get(g.key, "1")),
                    basket_weight=seed.BASKET.get(g.key, 0),
                )
            )
    await session.flush()
    goods, recipes = await keys(Good), await keys(Recipe)
    for r in seed.RECIPES.values():
        if r.key not in recipes:
            rec = Recipe(key=r.key, name=r.name, sector_id=sectors[r.sector])
            session.add(rec)
            await session.flush()
            for role, items in (("input", r.inputs), ("output", r.outputs)):
                for gk, qty in items.items():
                    session.add(
                        RecipeItem(
                            recipe_id=rec.id, good_id=goods[gk], quantity=qty, role=role
                        )
                    )
    projects, milestones = await keys(ProjectType), await keys(MilestoneType)
    for p in seed.PROJECTS.values():
        if p.key not in projects:
            session.add(
                ProjectType(
                    key=p.key,
                    name=p.name,
                    cost_major=p.cost_major,
                    cost_points=p.cost_points,
                    duration_cycles=p.duration_cycles,
                    production_bonus=p.effects.get("production_bonus", 0),
                    freight_discount=p.effects.get("freight_discount", 0),
                    trade_enabled=bool(p.effects.get("trade_enabled", 0)),
                )
            )
    for m in seed.MILESTONES.values():
        if m.key not in milestones:
            session.add(
                MilestoneType(
                    key=m.key, name=m.name, points=m.points, threshold=m.threshold
                )
            )
    await session.flush()


def _translated[T: (GoodData, RecipeData, ProjectData, MilestoneData)](
    items: Iterable[T],
) -> dict[str, T]:
    """The entries by key. The names are stored in English, so they are translated here."""
    return {
        item.key: msgspec.structs.replace(item, name=tr(item.name)) for item in items
    }


async def get_sectors(session: AsyncSession) -> dict[str, SectorData]:
    rows = (
        await session.execute(
            select(
                Sector.id, Sector.key, Sector.name, Sector.cost_points, Sector.starter
            ).order_by(Sector.id)
        )
    ).all()
    by_id = {r[0]: r[1] for r in rows}
    reqs: dict[int, list[str]] = {}
    for sid, rid in (
        await session.execute(
            select(SectorRequirement.sector_id, SectorRequirement.requires_id)
        )
    ).all():
        reqs.setdefault(sid, []).append(by_id[rid])
    return {
        key: SectorData(
            sector_id,
            key,
            tr(name),
            cost,
            starter,
            tuple(sorted(reqs.get(sector_id, []))),
        )
        for sector_id, key, name, cost, starter in rows
    }


async def get_sector(session: AsyncSession, key: str) -> SectorData:
    sectors = await get_sectors(session)
    if key not in sectors:
        raise NotFound(
            tr("Unknown sector. Valid keys: {sectors}", sectors=", ".join(sectors))
        )
    return sectors[key]


async def get_goods(session: AsyncSession) -> dict[str, GoodData]:
    rows = await session.execute(
        select(
            Good.id,
            Good.key,
            Good.name,
            GoodCategory.key,
            Sector.key,
            Good.ref_price,
            Good.basket_weight,
        )
        .join(GoodCategory, GoodCategory.id == Good.category_id)
        .join(Sector, Sector.id == Good.sector_id)
        .order_by(Good.id)
    )
    return _translated(GoodData(*r) for r in rows.all())


async def get_recipes(session: AsyncSession) -> dict[str, RecipeData]:
    base = (
        await session.execute(
            select(Recipe.id, Recipe.key, Recipe.name, Recipe.sector_id, Sector.key)
            .join(Sector, Sector.id == Recipe.sector_id)
            .order_by(Recipe.id)
        )
    ).all()
    items = (
        await session.execute(
            select(
                RecipeItem.recipe_id, RecipeItem.role, Good.key, RecipeItem.quantity
            ).join(Good, Good.id == RecipeItem.good_id)
        )
    ).all()
    out = _translated(RecipeData(*r) for r in base)
    by_id = {r.id: r for r in out.values()}
    for rid, role, gk, qty in items:
        (by_id[rid].inputs if role == "input" else by_id[rid].outputs)[gk] = qty
    return out


async def get_recipe(session: AsyncSession, key: str) -> RecipeData:
    recipes = await get_recipes(session)
    if key not in recipes:
        raise NotFound(
            tr("Unknown recipe. Valid keys: {recipes}", recipes=", ".join(recipes))
        )
    return recipes[key]


async def get_projects(session: AsyncSession) -> dict[str, ProjectData]:
    rows = await session.execute(
        select(
            ProjectType.id,
            ProjectType.key,
            ProjectType.name,
            ProjectType.cost_major,
            ProjectType.cost_points,
            ProjectType.duration_cycles,
            ProjectType.production_bonus,
            ProjectType.freight_discount,
            ProjectType.trade_enabled,
        ).order_by(ProjectType.id)
    )
    return _translated(ProjectData(*r) for r in rows.all())


async def get_project(session: AsyncSession, key: str) -> ProjectData:
    projects = await get_projects(session)
    if key not in projects:
        raise NotFound(
            tr("Unknown project. Valid keys: {projects}", projects=", ".join(projects))
        )
    return projects[key]


async def get_milestones(session: AsyncSession) -> dict[str, MilestoneData]:
    rows = await session.execute(
        select(
            MilestoneType.id,
            MilestoneType.key,
            MilestoneType.name,
            MilestoneType.points,
            MilestoneType.threshold,
        )
    )
    return _translated(MilestoneData(*r) for r in rows.all())
