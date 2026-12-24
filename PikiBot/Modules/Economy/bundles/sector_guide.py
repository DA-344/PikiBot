"""Interactive Components V2 guide to the country's sector tree."""

from __future__ import annotations

from time import time
from typing import TYPE_CHECKING

import msgspec
import rcrd

from ..domain import catalog, countries, government
from ..domain.catalog import GoodData, MilestoneData, RecipeData, SectorData
from .base import (
    ACCENT_COLOR,
    COMPONENTS_V2,
    Source,
    answer,
    component_state,
    economy_card,
    navigation_row,
)

if TYPE_CHECKING:
    from ..core.runtime import Economy


class SectorGuide:
    """A paginated sector map with costs, requirements, goods, and recipes."""

    def __init__(
        self,
        user_id: int,
        sectors: dict[str, SectorData],
        unlocked: set[str],
        points: int,
        goods: dict[str, GoodData],
        recipes: dict[str, RecipeData],
        milestones: dict[str, MilestoneData],
        *,
        current_key: str | None = None,
        expires: float | None = None,
    ) -> None:
        self.user_id = user_id
        self.sectors = sectors
        self.unlocked = unlocked
        self.points = points
        self.goods = goods
        self.recipes = recipes
        self.milestones = milestones
        self.current_key = current_key or next(iter(sectors))
        self.expires = time() + 600 if expires is None else expires

    @classmethod
    def from_state(cls, data: dict) -> SectorGuide:
        sectors = msgspec.convert(data["sectors"], type=dict[str, SectorData])
        return cls(
            data["user_id"],
            {key: sectors[key] for key in data["sector_order"]},
            set(data["unlocked"]),
            data["points"],
            msgspec.convert(data["goods"], type=dict[str, GoodData]),
            msgspec.convert(data["recipes"], type=dict[str, RecipeData]),
            msgspec.convert(data["milestones"], type=dict[str, MilestoneData]),
            current_key=data["current_key"],
            expires=data["expires"],
        )

    @staticmethod
    def _pretty(key: str) -> str:
        return key.replace("_", " ").title()

    def _tree(self) -> str:
        children: dict[str, list[str]] = {key: [] for key in self.sectors}
        roots = [key for key, item in self.sectors.items() if not item.requires]
        for key, item in self.sectors.items():
            if item.requires:
                children[item.requires[0]].append(key)

        def branch(key: str, depth: int = 0) -> list[str]:
            item = self.sectors[key]
            mark = "✅" if key in self.unlocked else ("🌱" if item.starter else "🔒")
            cost = "starter" if item.starter else f"{item.cost_points} pts"
            extra_needs = (
                f" (also needs {', '.join(self.sectors[req].name for req in item.requires[1:])})"
                if len(item.requires) > 1
                else ""
            )
            prefix = "   " * depth + ("└─ " if depth else "")
            lines = [f"{prefix}{mark} {item.name} · {cost}{extra_needs}"]
            for child in children[key]:
                lines.extend(branch(child, depth + 1))
            return lines

        lines = ["**Country development map** · ✅ open · 🔒 locked · 🌱 starter"]
        lines.extend(line for root in roots for line in branch(root))
        rewards = ", ".join(
            f"{item.name} (+{item.points})" for item in self.milestones.values()
        )
        lines.append(
            f"\n**Points:** {self.points} available. Earned automatically at cycle end from milestones: {rewards}."
        )
        return "\n".join(lines)

    def _recipe_line(self, recipe: RecipeData) -> str:
        def items(values: dict[str, int]) -> str:
            if not values:
                return "nothing"
            return ", ".join(
                f"{quantity} {self.goods[key].name if key in self.goods else self._pretty(key)}"
                for key, quantity in values.items()
            )

        return f"• **{recipe.name}**: {items(recipe.inputs)} → {items(recipe.outputs)}"

    def render(self) -> list[rcrd.MessageComponent]:
        sector = self.sectors[self.current_key]
        available = self.current_key in self.unlocked
        status = "✅ Open for this country" if available else "🔒 Not open yet"
        needs = (
            ", ".join(self.sectors[key].name for key in sector.requires)
            or "None — this is a starter sector"
        )
        goods = [
            good.name for good in self.goods.values() if good.sector == self.current_key
        ]
        recipes = [
            recipe
            for recipe in self.recipes.values()
            if recipe.sector == self.current_key
        ]

        if available:
            unlock_text = "This sector is open. The government can give a company permission to use it with `eco sectors license`."
        elif any(key not in self.unlocked for key in sector.requires):
            missing = ", ".join(
                self.sectors[key].name
                for key in sector.requires
                if key not in self.unlocked
            )
            unlock_text = f"First open: **{missing}**. Then unlock this sector with `eco sectors unlock`."
        else:
            unlock_text = f"The government can unlock it with `eco sectors unlock`. The country has **{self.points}** points; this costs **{sector.cost_points}**."

        detail = (
            f"## {sector.name}\n**{status}** · {'Starter sector' if sector.starter else f'{sector.cost_points} development points'}\n\n"
            f"**Needs first:** {needs}\n"
            f"**Goods:** {', '.join(goods) if goods else 'No goods listed'}\n\n"
            f"**What companies can make**\n{chr(10).join(self._recipe_line(recipe) for recipe in recipes) or 'No recipes listed.'}\n\n"
            f"**Next step:** {unlock_text}"
        )
        keys = list(self.sectors)
        index = keys.index(self.current_key)
        container = rcrd.Container(
            [
                rcrd.TextDisplay(self._tree()[:4000]),
                rcrd.Separator(),
                rcrd.TextDisplay(detail[:3500]),
                rcrd.Separator(),
                rcrd.TextDisplay(
                    f"Sector {index + 1} of {len(keys)} · `/eco sectors list`"
                ),
            ],
            accent_color=ACCENT_COLOR,
        )
        data = msgspec.to_builtins(vars(self))
        data["sector_order"] = keys
        first = index // 25 * 25
        options = [
            rcrd.SelectOption(
                self.sectors[key].name[:100],
                key,
                description=(
                    "Unlocked"
                    if key in self.unlocked
                    else f"Costs {self.sectors[key].cost_points} points"
                )[:100],
                default=key == self.current_key,
            )
            for key in keys[first : first + 25]
        ]
        select = rcrd.StringSelect(
            "economy:sectors:pick",
            options,
            placeholder="Pick a sector to see what it unlocks",
            cache_data=data,
        )
        return [
            container,
            rcrd.ActionRow([select]),
            navigation_row("economy:sectors", data, index, len(keys) - 1),
        ]


async def open_sectors(eco: Economy, source: Source) -> None:
    """Respond with the sector guide of the country."""
    assert source.author is not None
    async with eco.session(source) as s:
        info = await eco.country(s, source)
        guide = SectorGuide(
            source.author.id,
            await catalog.get_sectors(s),
            await countries.unlocked_sectors(s, info.id),
            await government.development_points(s, info.id),
            await catalog.get_goods(s),
            await catalog.get_recipes(s),
            await catalog.get_milestones(s),
        )
    await answer(source, components=guide.render(), flags=COMPONENTS_V2, ephemeral=True)


class SectorControls(rcrd.Bundle):
    @rcrd.component_listener("economy:sectors:{action}")
    async def navigate_sector_guide(
        self, interaction: rcrd.Interaction, action: str
    ) -> None:
        data = await component_state(
            interaction, "Open your own sector guide with `/eco sectors list`."
        )
        if data is None:
            return
        if action == "close":
            components = economy_card(
                "Sector guide closed. Open it again with `/eco sectors list`."
            )
        else:
            guide = SectorGuide.from_state(data)
            keys = list(guide.sectors)
            if action == "pick":
                guide.current_key = interaction.values[0]
            else:
                index = keys.index(guide.current_key) + (1 if action == "next" else -1)
                guide.current_key = keys[min(len(keys) - 1, max(0, index))]
            components = guide.render()
        await interaction.update(components=components, flags=COMPONENTS_V2)
