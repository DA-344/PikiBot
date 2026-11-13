"""Interactive, in-chat handbook for the Economy module."""

from __future__ import annotations

import discord

from .base import text_view


class _GuideChapterRow(discord.ui.ActionRow):
    def __init__(self, guide: EconomyGuideView) -> None:
        self.guide = guide
        super().__init__()
        self.chapter.options = [
            discord.SelectOption(label=title, value=str(index), default=index == guide.page)
            for index, (title, _) in enumerate(guide.PAGES)
        ]

    @discord.ui.select(placeholder="Jump to a chapter")
    async def chapter(self, interaction: discord.Interaction, select: discord.ui.Select["_GuideChapterRow"]) -> None:
        await self.guide._choose_page(interaction, int(select.values[0]))


class _GuideNavigationRow(discord.ui.ActionRow):
    def __init__(self, guide: EconomyGuideView) -> None:
        self.guide = guide
        super().__init__()
        self.previous.disabled = guide.page == 0
        self.next_page.disabled = guide.page == len(guide.PAGES) - 1

    @discord.ui.button(label="Previous", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button["_GuideNavigationRow"]) -> None:
        await self.guide._move_page(interaction, -1)

    @discord.ui.button(label="Next", emoji="▶️", style=discord.ButtonStyle.primary)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button["_GuideNavigationRow"]) -> None:
        await self.guide._move_page(interaction, 1)

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button["_GuideNavigationRow"]) -> None:
        await self.guide._close_guide(interaction)


class EconomyGuideView(discord.ui.LayoutView):
    """A small Components V2 handbook with chapter selection and page controls."""

    PAGES = (
        (
            "📖 Getting Started",
            "Every server has its own money and companies. When an admin sets up a new economy, its treasury starts with **{starting_funds}**. "
            "That money belongs to the country, not to each person, so your own balance will still be zero. "
            "If this economy was set up earlier, an admin can add starter money with `eco mint AMOUNT`.\n\n"
            "Start with `eco join`, then check `eco balance`. The next chapter shows how to get your first paycheck. "
            "Open this guide again with `/eco guide`, or type `/` to see every command.",
        ),
        (
            "💵 Get Your First Money",
            "In a brand-new server, the easiest way to earn your first money is to work for a public company. An admin can set a government representative with `gov representative @member`.\n\n"
            "The representative can create a public company with `company create NAME SECTOR public`, then move starter money from the treasury with `gov sectors fund COMPANY_ID AMOUNT`. "
            "They can post a job with `company job post`. Find it with `company job list`, take it with `company job take JOB_ID`, and work with `company job work`.\n\n"
            "Your pay arrives when the cycle ends, as long as you finish the required shifts. Check `gov decrees` for the work limits. Once you have some money, you can start your own company or deposit money into it.",
        ),
        (
            "🧑‍🌾 Citizens and Workers",
            "Find a job with `company job list` and take it with `company job take JOB_ID`. Use `company job work` to record a shift. "
            "Each shift takes time: wait for it to finish before recording another one. There is also a limit on your total work each day.\n\n"
            "The listed pay is for the whole cycle. You get it when the cycle ends if you did the required work. "
            "See `gov decrees` for the limits, or leave a job with `company job quit EMPLOYMENT_ID`.",
        ),
        (
            "🏭 Start and Fund a Company",
            "Use `company create NAME SECTOR TYPE`. The suggestions show which sectors are open and which company types you can choose. "
            "Only the government can create a public company.\n\n"
            "Use `company all` to browse companies and `company info COMPANY_ID` to see its money, goods, and work capacity. "
            "To add money to your own company, use `company deposit COMPANY_ID AMOUNT`. You need money in the company account to buy supplies and pay workers.\n\n"
            "Each company can only make goods from its sector. See `company recipes` for what it can make.",
        ),
        (
            "⚙️ Buy Supplies and Produce Goods",
            "1. Look at what's for sale with `market` and what goods exist with `market goods`.\n"
            "2. Buy supplies for your company with `market buy OFFER_ID QUANTITY COMPANY_ID`.\n"
            "3. Make something with `company produce COMPANY_ID RECIPE RUNS`.\n"
            "4. Check the result with `company info COMPANY_ID`.\n\n"
            "Your production limit resets each cycle. Workers and government projects can raise it. The produce command shows how much you have left.",
        ),
        (
            "🛒 Sell Goods and Earn Revenue",
            "Put goods up for sale with `market sell GOOD QUANTITY UNIT_PRICE COMPANY_ID`. Those goods stay set aside until they sell or you cancel the offer.\n\n"
            "Other players can find your offer in `market`. The money from a sale goes to the company. Use `market cancel OFFER_ID COMPANY_ID` to get unsold goods back.\n\n"
            "See recent prices with `market prices` and your own goods with `market stock`.",
        ),
        (
            "👥 Hire and Pay Workers",
            "Post a job with `company job post COMPANY_ID TITLE WAGE SHIFTS HOURS SLOTS`. The wage is the total pay for one cycle. Keep the shifts and hours within the limits in `gov decrees`.\n\n"
            "Workers take the job with `company job take JOB_ID` and record shifts with `company job work`. You do not need to pay them by hand: pay is sent at the end of the cycle.\n\n"
            "Make sure the company has enough money. A worker only gets paid if they finish the required shifts and the company can cover the cost.",
        ),
        (
            "🏦 Why Can't I Get a Loan?",
            "Loans are for the government, not for a new citizen or a new company. A new country usually cannot borrow right away: it needs recent tax income, and the bank needs money in its reserves.\n\n"
            "Check `bank` to see what the country can borrow. The bot owner can add money to bank reserves with `bank capitalize`. Until then, use the starter money in the treasury to fund a public company, create jobs, and get the economy moving.\n\n"
            "Be careful with loans: the country must make payments from its treasury, and missed payments can block new loans.",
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
    ) -> None:
        super().__init__(timeout=600)
        self.user_id = user_id
        self.page = 0
        self.cycle_hours = cycle_hours
        self.max_shifts = max_shifts
        self.max_hours = max_hours
        self.max_shift_hours = max_shift_hours
        self.starting_funds = starting_funds
        self._render()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Open your own guide with `/eco guide`.", ephemeral=True)
            return False
        return True

    def _render(self) -> None:
        self.clear_items()
        title, body = self.PAGES[self.page]
        body = body.replace("{starting_funds}", self.starting_funds)
        if self.page == 2:
            cycle = f" This server's cycles last {self.cycle_hours} hours." if self.cycle_hours else ""
            if self.max_shifts is not None and self.max_hours is not None and self.max_shift_hours is not None:
                body += (
                    f"\n\n**Current limits:** up to {self.max_shifts} shifts and {self.max_hours} hours per cycle; "
                    f"each shift can last up to {self.max_shift_hours} hours.{cycle}"
                )
            else:
                body += cycle

        container = discord.ui.Container(accent_color=discord.Color.dark_teal())
        container.add_item(discord.ui.TextDisplay(f"## {title}\n\n{body}"))
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(f"Chapter {self.page + 1} of {len(self.PAGES)} · `eco guide`"))
        self.add_item(container)

        self.add_item(_GuideChapterRow(self))
        self.add_item(_GuideNavigationRow(self))

    async def _choose_page(self, interaction: discord.Interaction, page: int) -> None:
        self.page = page
        self._render()
        await interaction.response.edit_message(view=self)

    async def _move_page(self, interaction: discord.Interaction, offset: int) -> None:
        self.page = min(len(self.PAGES) - 1, max(0, self.page + offset))
        self._render()
        await interaction.response.edit_message(view=self)

    async def _close_guide(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(view=text_view("Guide closed. Reopen it any time with `/eco guide`."))
