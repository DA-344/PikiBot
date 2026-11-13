"""Interactive Components V2 guide to the country's sector tree."""

from __future__ import annotations

import discord

from ..domain.catalog import GoodData, MilestoneData, RecipeData, SectorData
from .base import text_view


class _SectorPickerRow(discord.ui.ActionRow):
    def __init__(self, guide: SectorGuideView) -> None:
        self.guide = guide
        super().__init__()
        self.sector.options = [
            discord.SelectOption(
                label=item.name[:100],
                value=key,
                description=("Unlocked" if key in guide.unlocked else f"Costs {item.cost_points} points")[:100],
                default=key == guide.current_key,
            )
            for key, item in guide.sectors.items()
        ]

    @discord.ui.select(placeholder="Pick a sector to see what it unlocks")
    async def sector(self, interaction: discord.Interaction, select: discord.ui.Select["_SectorPickerRow"]) -> None:
        await self.guide.show_sector(interaction, select.values[0])


class _SectorNavigationRow(discord.ui.ActionRow):
    def __init__(self, guide: SectorGuideView) -> None:
        self.guide = guide
        super().__init__()
        keys = list(guide.sectors)
        index = keys.index(guide.current_key)
        self.previous.disabled = index == 0
        self.next.disabled = index == len(keys) - 1

    @discord.ui.button(label="Previous", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button["_SectorNavigationRow"]) -> None:
        await self.guide.move(interaction, -1)

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.primary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button["_SectorNavigationRow"]) -> None:
        await self.guide.move(interaction, 1)

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button["_SectorNavigationRow"]) -> None:
        await interaction.response.edit_message(view=text_view("Sector guide closed. Open it again with `/gov sectors`."))


class SectorGuideView(discord.ui.LayoutView):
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
    ) -> None:
        super().__init__(timeout=600)
        self.user_id = user_id
        self.sectors = sectors
        self.unlocked = unlocked
        self.points = points
        self.goods = goods
        self.recipes = recipes
        self.milestones = milestones
        self.current_key = next(iter(sectors))
        self._render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Open your own sector guide with `/gov sectors`.", ephemeral=True)
            return False
        return True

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
            extra_needs = f" (also needs {', '.join(self.sectors[req].name for req in item.requires[1:])})" if len(item.requires) > 1 else ""
            prefix = "   " * depth + ("└─ " if depth else "")
            lines = [f"{prefix}{mark} {item.name} · {cost}{extra_needs}"]
            for child in children[key]:
                lines.extend(branch(child, depth + 1))
            return lines

        lines = ["**Country development map** · ✅ open · 🔒 locked · 🌱 starter"]
        lines.extend(line for root in roots for line in branch(root))
        rewards = ", ".join(f"{item.name} (+{item.points})" for item in self.milestones.values())
        lines.append(f"\n**Points:** {self.points} available. Earned automatically at cycle end from milestones: {rewards}.")
        return "\n".join(lines)

    def _recipe_line(self, recipe: RecipeData) -> str:
        def items(values: dict[str, int]) -> str:
            if not values:
                return "nothing"
            return ", ".join(f"{quantity} {self.goods[key].name if key in self.goods else self._pretty(key)}" for key, quantity in values.items())

        return f"• **{recipe.name}**: {items(recipe.inputs)} → {items(recipe.outputs)}"

    def _render(self) -> None:
        self.clear_items()
        sector = self.sectors[self.current_key]
        available = self.current_key in self.unlocked
        status = "✅ Open for this country" if available else "🔒 Not open yet"
        needs = ", ".join(self.sectors[key].name for key in sector.requires) or "None — this is a starter sector"
        goods = [good.name for good in self.goods.values() if good.sector == self.current_key]
        recipes = [recipe for recipe in self.recipes.values() if recipe.sector == self.current_key]

        if available:
            unlock_text = "This sector is open. The government can give a company permission to use it with `gov sectors license`."
        elif any(key not in self.unlocked for key in sector.requires):
            missing = ", ".join(self.sectors[key].name for key in sector.requires if key not in self.unlocked)
            unlock_text = f"First open: **{missing}**. Then unlock this sector with `gov sectors unlock`."
        else:
            unlock_text = f"The government can unlock it with `gov sectors unlock`. The country has **{self.points}** points; this costs **{sector.cost_points}**."

        detail = (
            f"## {sector.name}\n**{status}** · {'Starter sector' if sector.starter else f'{sector.cost_points} development points'}\n\n"
            f"**Needs first:** {needs}\n"
            f"**Goods:** {', '.join(goods) if goods else 'No goods listed'}\n\n"
            f"**What companies can make**\n{chr(10).join(self._recipe_line(recipe) for recipe in recipes) or 'No recipes listed.'}\n\n"
            f"**Next step:** {unlock_text}"
        )
        container = discord.ui.Container(accent_color=discord.Color.dark_teal())
        container.add_item(discord.ui.TextDisplay(self._tree()))
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(detail[:3500]))
        container.add_item(discord.ui.Separator())
        keys = list(self.sectors)
        container.add_item(discord.ui.TextDisplay(f"Sector {keys.index(self.current_key) + 1} of {len(keys)} · `/gov sectors`"))
        self.add_item(container)
        self.add_item(_SectorPickerRow(self))
        self.add_item(_SectorNavigationRow(self))

    async def show_sector(self, interaction: discord.Interaction, key: str) -> None:
        self.current_key = key
        self._render()
        await interaction.response.edit_message(view=self)

    async def move(self, interaction: discord.Interaction, offset: int) -> None:
        keys = list(self.sectors)
        index = keys.index(self.current_key)
        self.current_key = keys[min(len(keys) - 1, max(0, index + offset))]
        self._render()
        await interaction.response.edit_message(view=self)
