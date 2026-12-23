"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Initial catalog seed. At runtime, the source of truth is the ``eco_sector``, ``eco_good``, ``eco_recipe``,
# and ``eco_project_type`` tables (see ``domain/catalog.py``); editing those rows changes the game without code changes.
from __future__ import annotations

from collections.abc import Mapping

import msgspec

from .enums import CompanyType

__all__ = (
    "BASKET",
    "CATEGORIES",
    "COMPANY_TYPES",
    "GOODS",
    "MILESTONES",
    "PROJECTS",
    "RECIPES",
    "REF_PRICES",
    "SECTORS",
    "GoodSpec",
    "MilestoneSpec",
    "ProjectSpec",
    "Recipe",
    "SectorSpec",
)

COMPANY_TYPES = tuple(company_type.value for company_type in CompanyType)


class GoodSpec(msgspec.Struct, frozen=True):
    key: str
    name: str
    category: str
    sector: str


class Recipe(msgspec.Struct, frozen=True):
    key: str
    name: str
    sector: str
    inputs: Mapping[str, int] = msgspec.field(default_factory=dict)
    outputs: Mapping[str, int] = msgspec.field(default_factory=dict)


class SectorSpec(msgspec.Struct, frozen=True):
    key: str
    name: str
    cost_points: int = 0
    requires: tuple[str, ...] = ()
    starter: bool = False


class ProjectSpec(msgspec.Struct, frozen=True):
    key: str
    name: str
    cost_major: int
    cost_points: int
    duration_cycles: int
    effects: Mapping[str, int] = msgspec.field(default_factory=dict)


class MilestoneSpec(msgspec.Struct, frozen=True):
    key: str
    name: str
    points: int
    threshold: int = 1


GOODS: dict[str, GoodSpec] = {
    g.key: g
    for g in (
        GoodSpec("wheat", "Wheat", "agricultural", "agriculture"),
        GoodSpec("vegetables", "Vegetables", "agricultural", "agriculture"),
        GoodSpec("bread", "Bread", "food", "agriculture"),
        GoodSpec("timber", "Timber", "materials", "forestry"),
        GoodSpec("planks", "Planks", "materials", "forestry"),
        GoodSpec("iron_ore", "Iron ore", "minerals", "mining"),
        GoodSpec("coal", "Coal", "minerals", "mining"),
        GoodSpec("iron", "Iron", "metals", "metallurgy"),
        GoodSpec("tools", "Tools", "tools", "metallurgy"),
        GoodSpec("fuel", "Fuel", "energy", "energy"),
        GoodSpec("components", "Components", "components", "industry"),
        GoodSpec("machinery", "Machinery", "machinery", "industry"),
    )
}

RECIPES: dict[str, Recipe] = {
    r.key: r
    for r in (
        Recipe("grow_wheat", "Grow wheat", "agriculture", {}, {"wheat": 10}),
        Recipe(
            "grow_vegetables", "Grow vegetables", "agriculture", {}, {"vegetables": 8}
        ),
        Recipe("bake_bread", "Bake bread", "agriculture", {"wheat": 4}, {"bread": 6}),
        Recipe("harvest_timber", "Harvest timber", "forestry", {}, {"timber": 10}),
        Recipe("saw_planks", "Saw planks", "forestry", {"timber": 5}, {"planks": 4}),
        Recipe("mine_iron_ore", "Mine iron ore", "mining", {}, {"iron_ore": 8}),
        Recipe("mine_coal", "Mine coal", "mining", {}, {"coal": 8}),
        Recipe(
            "smelt_iron",
            "Smelt iron",
            "metallurgy",
            {"iron_ore": 4, "coal": 2},
            {"iron": 3},
        ),
        Recipe(
            "forge_tools",
            "Forge tools",
            "metallurgy",
            {"iron": 3, "planks": 1},
            {"tools": 2},
        ),
        Recipe("refine_fuel", "Refine fuel", "energy", {"coal": 4}, {"fuel": 3}),
        Recipe(
            "make_components",
            "Make components",
            "industry",
            {"iron": 2, "fuel": 1},
            {"components": 3},
        ),
        Recipe(
            "assemble_machinery",
            "Assemble machinery",
            "industry",
            {"components": 4, "iron": 3, "fuel": 2},
            {"machinery": 1},
        ),
    )
}

SECTORS: dict[str, SectorSpec] = {
    s.key: s
    for s in (
        SectorSpec("agriculture", "Agriculture", starter=True),
        SectorSpec("forestry", "Forestry", starter=True),
        SectorSpec("mining", "Mining", 5, ("forestry",)),
        SectorSpec("energy", "Energy", 6, ("mining",)),
        SectorSpec("metallurgy", "Metallurgy", 8, ("mining",)),
        SectorSpec("industry", "Advanced industry", 15, ("metallurgy", "energy")),
    )
}

PROJECTS: dict[str, ProjectSpec] = {
    p.key: p
    for p in (
        ProjectSpec(
            "port",
            "Trade port",
            5_000,
            3,
            3,
            {"trade_enabled": 1, "freight_discount": 1},
        ),
        ProjectSpec(
            "logistics",
            "Logistics network",
            10_000,
            5,
            5,
            {"production_bonus": 1, "freight_discount": 1},
        ),
        ProjectSpec(
            "research_center", "Research centre", 20_000, 8, 8, {"production_bonus": 2}
        ),
    )
}

MILESTONES: dict[str, MilestoneSpec] = {
    m.key: m
    for m in (
        MilestoneSpec("first_company", "First company founded", 2),
        MilestoneSpec("five_employed", "Five citizens employed", 3, 5),
        MilestoneSpec(
            "market_activity",
            "Sales to at least 3 distinct counterparties in one cycle",
            3,
            3,
        ),
        MilestoneSpec("first_international_trade", "First cross-server trade", 4),
        MilestoneSpec("first_project_done", "First domestic project completed", 3),
    )
}


# Reference price (major currency units) when no sales have yet been observed for a good.
REF_PRICES: dict[str, str] = {
    "wheat": "2",
    "vegetables": "3",
    "bread": "4",
    "timber": "3",
    "planks": "5",
    "iron_ore": "4",
    "coal": "3",
    "iron": "10",
    "tools": "25",
    "fuel": "8",
    "components": "20",
    "machinery": "120",
}

# Consumption basket for the price index (relative weights).
BASKET: dict[str, int] = {
    "bread": 4,
    "vegetables": 3,
    "wheat": 2,
    "fuel": 2,
    "tools": 1,
    "planks": 1,
}


CATEGORIES: dict[str, str] = {
    "agricultural": "Agricultural",
    "food": "Food",
    "materials": "Materials",
    "minerals": "Minerals",
    "metals": "Metals",
    "tools": "Tools",
    "energy": "Energy",
    "components": "Components",
    "machinery": "Machinery",
}
