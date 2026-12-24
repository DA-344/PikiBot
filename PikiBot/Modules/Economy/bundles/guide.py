"""Interactive, in-chat handbook for the Economy module."""

from __future__ import annotations

from time import time
from typing import TYPE_CHECKING

import rcrd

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


class EconomyGuide:
    """A small Components V2 handbook with chapter selection and page controls."""

    PAGES = (
        (
            "📖 Getting started",
            "Open the menu with `eco menu`. Everything can be done with its buttons, and **What to do next** always suggests a good step.\n\n"
            "Every server is a country with its own money. You start with nothing: get a job, or start a company.\n\n"
            "Money and limits are counted by **day**. The menu shows when the day ends.\n\n"
            "-# `eco menu` · `eco join` · `eco balance` · `eco pay` · `eco history`",
        ),
        (
            "🛠️ Jobs",
            "Go to **Jobs**, press **Find a job** and apply. Then press **Work a shift**.\n\n"
            "A shift takes some time, so wait until it ends to start another one. You are paid when the day ends, but only if you finished every shift.\n\n"
            "-# `eco job list` · `eco job take` · `eco job work` · `eco job quit`",
        ),
        (
            "🏭 Companies",
            "Go to **Companies** and press **Start a company**. Choose what it produces and who owns it.\n\n"
            "• **Produce** makes goods. Some need supplies, which you can buy in the market for the company.\n"
            "• **Hire** posts a job. Every worker raises how much you can produce.\n"
            "• **Add money** pays for supplies and wages. Wages are paid automatically when the day ends.\n\n"
            "-# `eco company create` · `eco company recipes` · `eco company produce` · `eco company dividend` · `eco shares list`",
        ),
        (
            "🛒 Market",
            "Press **Buy** next to an offer, or **Sell goods** to offer yours. Goods that you sell are set aside until somebody buys them. "
            "Press **Take back** to cancel.\n\n"
            "**Other countries** has goods from other servers. The leader has to add money with `eco trade deposit` before the country can be paid for its exports.\n\n"
            "-# `eco market offers` · `eco market sell` · `eco market stock` · `eco trade offers` · `eco rate show`",
        ),
        (
            "🏛️ Country",
            "The leader manages the treasury, the rules and the public companies. Go to **Country** to see them, and to vote.\n\n"
            "**For the first leader:** the treasury of a new country has **{starting_funds}**. Start a *public* company, open it, choose **Fund from the treasury** in its menu, and hire people. "
            "That is how money reaches the citizens.\n\n"
            "Taxes and other policies are created with `eco policies wizard`.\n\n"
            "-# `eco info` · `eco decrees list` · `eco elections status` · `eco proposals list` · `eco sectors list` · `eco projects list`",
        ),
        (
            "🏦 Loans",
            "Loans are for the country, not for citizens or companies. `eco bank status` shows how much it can borrow, which depends on its recent tax revenue and on the reserves of the bank.\n\n"
            "Use `eco bank loan` to see the terms before accepting. The treasury makes the payments, and missed payments block new loans.\n\n"
            "-# `eco bank status` · `eco bank loan` · `eco bank loans` · `eco bank repay`",
        ),
        (
            "⌨️ Commands",
            "The buttons of the menu do almost everything, but there is a command for everything too. All of them start with `eco`, followed by what they are about:\n\n"
            "**For you**\n"
            "• `eco job`: find a job and work.\n"
            "• `eco company`: your companies, with their money and production.\n"
            "• `eco shares`: who owns every company.\n"
            "• `eco market`: buy and sell in the country.\n"
            "• `eco trade`: goods from other countries.\n\n"
            "**For the country**\n"
            "• `eco elections` and `eco proposals`: vote.\n"
            "• `eco decrees` and `eco policies`: rules and taxes.\n"
            "• `eco sectors` and `eco projects`: development.\n"
            "• `eco bank`: loans.\n"
            "• `eco rate`: the value of the currency.\n\n"
            "**For administrators**\n"
            "• `eco admin`: found the country, choose its leader and issue money.",
        ),
    )

    def __init__(
        self,
        user_id: int,
        *,
        cycle_hours: int | None = None,
        max_shifts: int | None = None,
        max_hours: int | None = None,
        max_shift_hours: int | None = None,
        starting_funds: str = "10,000",
        page: int = 0,
        expires: float | None = None,
    ) -> None:
        self.user_id = user_id
        self.page = page
        self.cycle_hours = cycle_hours
        self.max_shifts = max_shifts
        self.max_hours = max_hours
        self.max_shift_hours = max_shift_hours
        self.starting_funds = starting_funds
        self.expires = time() + 600 if expires is None else expires

    def render(self) -> list[rcrd.MessageComponent]:
        title, body = self.PAGES[self.page]
        body = body.replace("{starting_funds}", self.starting_funds)
        if self.page == 1:
            cycle = (
                f" A day lasts {self.cycle_hours} hours." if self.cycle_hours else ""
            )
            if (
                self.max_shifts is not None
                and self.max_hours is not None
                and self.max_shift_hours is not None
            ):
                body += (
                    f"\n\n**Limits here:** {self.max_shifts} shifts and {self.max_hours} hours per day, "
                    f"and {self.max_shift_hours} hours per shift.{cycle}"
                )
            else:
                body += cycle

        data = vars(self)
        container = rcrd.Container(
            [
                rcrd.TextDisplay(f"## {title}\n\n{body}"),
                rcrd.Separator(),
                rcrd.TextDisplay(
                    f"Chapter {self.page + 1} of {len(self.PAGES)} · `eco guide`"
                ),
            ],
            accent_color=ACCENT_COLOR,
        )
        options = [
            rcrd.SelectOption(title, str(index), default=index == self.page)
            for index, (title, _) in enumerate(self.PAGES)
        ]
        select = rcrd.StringSelect(
            "economy:guide:chapter",
            options,
            placeholder="Jump to a chapter",
            cache_data=data,
        )
        return [
            container,
            rcrd.ActionRow([select]),
            navigation_row("economy:guide", data, self.page, len(self.PAGES) - 1),
        ]


async def open_guide(eco: Economy, source: Source) -> None:
    """Respond with the guide, which has the limits of the server."""
    assert source.author is not None
    async with eco.session(source) as s:
        info = await eco.country(s, source)
        rules = await eco.rules(s, info)
    guide = EconomyGuide(
        source.author.id,
        cycle_hours=info.cycle_seconds // 3600,
        max_shifts=rules["labor.max_shifts_per_cycle"],
        max_hours=rules["labor.max_hours_per_cycle"],
        max_shift_hours=rules["labor.max_hours_per_shift"],
        starting_funds=info.fmt(
            eco.settings.starting_treasury_major * 10**info.decimals
        ),
    )
    await answer(source, components=guide.render(), flags=COMPONENTS_V2, ephemeral=True)


class GuideControls(rcrd.Bundle):
    @rcrd.component_listener("economy:guide:{action}")
    async def navigate_economy_guide(
        self, interaction: rcrd.Interaction, action: str
    ) -> None:
        data = await component_state(
            interaction, "Open your own guide with `/eco guide`."
        )
        if data is None:
            return
        if action == "close":
            components = economy_card(
                "Guide closed. Reopen it any time with `/eco guide`."
            )
        else:
            guide = EconomyGuide(**data)
            if action == "chapter":
                guide.page = int(interaction.values[0])
            else:
                guide.page = min(
                    len(guide.PAGES) - 1,
                    max(0, guide.page + (1 if action == "next" else -1)),
                )
            components = guide.render()
        await interaction.update(components=components, flags=COMPONENTS_V2)
