"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The pages of the economy menu. They only read data: the actions of their buttons are in ``menu.py``.
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

import rcrd
from sqlalchemy import func, select

from ..core.enums import (
    AccountKind,
    CompanyType,
    ElectionStatus,
    GovernmentType,
    LedgerEntryKind,
    ProposalStatus,
)
from ..core.errors import InvalidInput, NoEconomy, NotCitizen
from ..core.i18n import LEDGER_KINDS, N_, tr, tr_value
from ..core.ledger import HistoryRow, Ledger
from ..core.models import (
    Candidate,
    Citizen,
    Company,
    Election,
    Employment,
    Project,
    ProjectType,
    Proposal,
)
from ..core.rules import describe
from ..domain import (
    catalog,
    companies,
    countries,
    government,
    inventory,
    market,
    production,
    stats,
    trade,
)
from .base import ACCENT_COLOR, COMPONENTS_V2, NO_PINGS, Source, button

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from PikiBot.API import Context

    from ..core.runtime import Economy
    from ..domain.countries import CountryInfo

__all__ = ("RULE_GROUPS", "open_page", "render")

# A message can have 40 components, and a row with a button uses three.
PAGE_SIZE = 6

TABS = (
    ("home", N_("Home"), "🏠"),
    ("jobs", N_("Jobs"), "🛠️"),
    ("market", N_("Market"), "🛒"),
    ("companies", N_("Companies"), "🏭"),
    ("country", N_("Country"), "🏛️"),
)
# The tab that is selected in the pages that are not a tab.
PARENTS = {
    "history": "home",
    "quit": "jobs",
    "openings": "jobs",
    "imports": "market",
    "company": "companies",
    "votes": "country",
    "ballot": "country",
    "rules": "country",
}
RULE_GROUPS = {
    "labor": N_("👷 Work and wages"),
    "business": N_("🏭 Companies"),
    "production": N_("⚙️ Production"),
    "market": N_("🛒 Market"),
    "trade": N_("🚢 Trade with other servers"),
    "citizen": N_("👋 Citizenship"),
    "gov": N_("🗳️ Elections and referendums"),
    "bank": N_("🏦 Debt"),
}

PRIMARY = rcrd.ButtonStyle.PRIMARY
SUCCESS = rcrd.ButtonStyle.SUCCESS
DANGER = rcrd.ButtonStyle.DANGER

type Parts = list[rcrd.MessageComponent]


def _when(moment: datetime, style: str = "R") -> str:
    return f"<t:{int(moment.timestamp())}:{style}>"


def _bar(value: int, total: int) -> str:
    """A progress bar, for values that are small enough to be counted."""
    if total <= 0:
        return ""
    size = min(total, 10)
    filled = min(size, value * size // total)
    return "▰" * filled + "▱" * (size - filled)


class Pages:
    """Builds the pages for one user, with a session that is open for as long as the object is used."""

    def __init__(
        self, eco: Economy, source: Source, session: AsyncSession, info: CountryInfo
    ) -> None:
        assert source.author is not None
        self.eco = eco
        self.source = source
        self.s = session
        self.info = info
        self.user_id = source.author.id
        self.is_government = info.representative_id == self.user_id
        self.go = partial(button, "go", self.user_id)
        self.do = partial(button, "do", self.user_id)

    async def citizen(self) -> tuple[int, int]:
        return await countries.get_citizen(self.s, self.info, self.user_id)

    async def citizen_id(self) -> int | None:
        try:
            return (await self.citizen())[0]
        except NotCitizen:
            return None

    def _pager(self, page: str, index: int, more: bool) -> list[rcrd.Button]:
        if not index and not more:
            return []
        return [
            self.go(
                f"{page}.{index - 1}", tr("Previous"), slot="prev", disabled=not index
            ),
            self.go(f"{page}.{index + 1}", tr("Next"), slot="next", disabled=not more),
        ]

    # -- home

    async def home(self) -> Parts:
        citizen_id, account = await self.citizen()
        info, cycle = self.info, self.info.cycle_now()
        _, end = info.cycle_bounds(cycle)
        balance = await Ledger.balance(self.s, account)
        text, step = await self._next_step(citizen_id, cycle, end)
        return [
            rcrd.TextDisplay(
                tr(
                    "## {country}\n# {balance}\n-# Your balance · Day {day} ends {end}",
                    country=info.name,
                    balance=info.fmt(balance),
                    day=cycle + 1,
                    end=_when(end),
                )
            ),
            rcrd.Separator(),
            rcrd.Section([tr("**What to do next**\n{step}", step=text)], step),
            rcrd.Separator(),
            rcrd.ActionRow(
                [
                    self.do("pay", tr("Send money"), "💸"),
                    self.go("history", tr("Transactions"), "📜"),
                    button("open", self.user_id, "guide", tr("How it works"), "📖"),
                ]
            ),
        ]

    async def _next_step(
        self, citizen_id: int, cycle: int, end: datetime
    ) -> tuple[str, rcrd.Button]:
        """Choose the one action that helps the user the most right now."""
        info = self.info
        if (
            info.representative_id is None
            and info.government_type is GovernmentType.APPOINTED
            and await self.eco.can_administer(self.source)
        ):
            return (
                tr(
                    "Your country has no leader. Choose who manages the treasury, the rules and the public companies."
                ),
                self.do("appoint", tr("Choose a leader"), "👑", style=PRIMARY),
            )
        rules = await self.eco.rules(self.s, info)
        jobs = await companies.list_employment(self.s, rules, citizen_id, cycle)
        if jobs:
            busy = await self._busy_until(citizen_id)
            if busy is not None:
                return (
                    tr("You are working. Your shift ends {end}.", end=_when(busy)),
                    self.go("jobs", tr("See my jobs"), "🛠️", style=PRIMARY),
                )
            if any(job.done < job.required for job in jobs):
                return (
                    tr("You have a shift to work today."),
                    self.do("work", tr("Work a shift"), "🛠️", style=PRIMARY),
                )
        managed = await companies.managed_companies(
            self.s, info, citizen_id, self.user_id
        )
        for company in managed:
            used = await production.runs_used(self.s, company.id, cycle)
            if used < await production.max_runs(self.s, rules, info, company.id):
                return (
                    tr(
                        "**{company}** can still produce goods today.",
                        company=company.name,
                    ),
                    self.go(
                        f"company.{company.id}", tr("Open company"), "🏭", style=PRIMARY
                    ),
                )
        if jobs:
            return (
                tr("You finished your shifts. You get paid {end}.", end=_when(end)),
                self.go(
                    "market", tr("Visit the market"), "🛒", slot="step", style=PRIMARY
                ),
            )
        if await companies.list_jobs(self.s, info):
            return (
                tr("Get a job to earn your first money."),
                self.go("openings", tr("Find a job"), "🔎", style=PRIMARY),
            )
        if managed:
            return (
                tr("Your companies are done for today. See what is for sale."),
                self.go(
                    "market", tr("Visit the market"), "🛒", slot="step", style=PRIMARY
                ),
            )
        return (
            tr("Nobody is hiring yet. Start a company, produce goods and sell them."),
            self.do("create", tr("Start a company"), "🏭", style=PRIMARY),
        )

    async def _busy_until(self, citizen_id: int) -> datetime | None:
        saved = await companies.work_cooldown(self.s, self.info.id, citizen_id)
        if saved is None:
            return None
        end = saved[0] + saved[1]
        return end if end > datetime.now(UTC) else None

    @staticmethod
    def _transaction(row: HistoryRow, goods: dict[str, catalog.GoodData]) -> str:
        """What a transaction was for. Only the notes of the users are shown as they were written."""
        kind = LedgerEntryKind(row.kind)
        if row.memo is None:
            return tr(LEDGER_KINDS[kind])
        if kind is LedgerEntryKind.TRANSFER:
            return row.memo
        # Sales have the key of the good: "3× bread", "import bread" or "export 3× bread".
        found = re.fullmatch(r"(import |export |)(\d+× |)(\w+)", row.memo)
        if found is None or found[3] not in goods:
            return tr(row.memo)
        text = f"{found[2]}{goods[found[3]].name}"
        if found[1] == "import ":
            return tr("Import of {goods}", goods=text)
        if found[1] == "export ":
            return tr("Export of {goods}", goods=text)
        return text

    async def history(self) -> Parts:
        _, account = await self.citizen()
        rows = await Ledger.history(self.s, account, 15)
        goods = await catalog.get_goods(self.s)
        lines = [
            f"{'🟢' if row.signed_amount > 0 else '🔴'} **{self.info.fmt(row.signed_amount)}** · "
            f"{self._transaction(row, goods)[:60]} · {_when(row.created_at.replace(tzinfo=UTC))}"
            for row in rows
        ]
        return [
            rcrd.TextDisplay(tr("## 📜 Transactions")),
            rcrd.Separator(),
            rcrd.TextDisplay("\n".join(lines) or tr("You have no transactions yet.")),
        ]

    # -- jobs

    async def jobs(self) -> Parts:
        citizen_id, _ = await self.citizen()
        cycle = self.info.cycle_now()
        _, end = self.info.cycle_bounds(cycle)
        rules = await self.eco.rules(self.s, self.info)
        jobs = await companies.list_employment(self.s, rules, citizen_id, cycle)
        busy = await self._busy_until(citizen_id)
        pending = any(job.done < job.required for job in jobs)
        if not jobs:
            status = tr("You do not have a job yet.")
        elif busy is not None:
            status = tr("⏳ You are working. Your shift ends {end}.", end=_when(busy))
        elif pending:
            status = tr("You have a shift to work.")
        else:
            status = tr(
                "✅ You are done for today. You get paid {end}.", end=_when(end)
            )
        parts: Parts = [rcrd.TextDisplay(tr("## 🛠️ Your jobs\n{status}", status=status))]
        if jobs:
            parts += [
                rcrd.Separator(),
                rcrd.TextDisplay(
                    "\n".join(
                        tr(
                            "**{company}** · {wage} per day\n"
                            "{bar} {done} of {required} shifts · {hours} h each",
                            company=job.company,
                            wage=self.info.fmt(job.wage),
                            bar=_bar(job.done, job.required),
                            done=job.done,
                            required=job.required,
                            hours=job.hours,
                        )
                        for job in jobs
                    )
                ),
                rcrd.TextDisplay(
                    tr("-# You are only paid if you finish every shift of the day.")
                ),
            ]
        row: list[rcrd.Button | rcrd.OverflowMenu] = []
        if jobs:
            row.append(
                self.do(
                    "work",
                    tr("Work a shift"),
                    "🛠️",
                    style=PRIMARY,
                    disabled=busy is not None or not pending,
                )
            )
        row.append(
            self.go(
                "openings",
                tr("Find a job"),
                "🔎",
                style=rcrd.ButtonStyle.SECONDARY if jobs else PRIMARY,
            )
        )
        if jobs:
            row.append(
                rcrd.OverflowMenu(
                    [
                        rcrd.OverflowMenuGroup(
                            [
                                rcrd.MenuActionItem(
                                    tr("Leave {company}", company=job.company),
                                    custom_id=f"eco:go:{self.user_id}:body:quit.{job.id}",
                                    style=rcrd.MenuActionItemStyle.DANGER,
                                )
                                for job in jobs[:8]
                            ],
                            label=tr("Leave a job"),
                        )
                    ]
                )
            )
        return [*parts, rcrd.ActionRow(row)]

    async def quit(self, job_id: int) -> Parts:
        citizen_id, _ = await self.citizen()
        company = (
            await self.s.execute(
                select(Company.name)
                .join(Employment, Employment.company_id == Company.id)
                .where(
                    Employment.id == job_id,
                    Employment.citizen_id == citizen_id,
                    Employment.active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if company is None:
            raise InvalidInput(tr("You do not have that job."))
        return [
            rcrd.TextDisplay(
                tr(
                    "## Leave {company}?\n"
                    "You will not be paid for today, even if you worked.",
                    company=company,
                )
            ),
            rcrd.ActionRow(
                [
                    self.do(f"quit.{job_id}", tr("Leave the job"), style=DANGER),
                    self.go("jobs", tr("Stay")),
                ]
            ),
        ]

    async def openings(self, index: int = 0) -> Parts:
        rows = await companies.list_jobs(self.s, self.info)
        shown = rows[index * PAGE_SIZE : (index + 1) * PAGE_SIZE]
        parts: Parts = [
            rcrd.TextDisplay(
                tr(
                    "## 🔎 Open jobs\n"
                    "The pay is for the whole day, after you finish every shift."
                )
            ),
            rcrd.Separator(),
        ]
        for job_id, title, company, wage, shifts, hours, slots in shown:
            parts.append(
                rcrd.Section(
                    [
                        tr(
                            "**{title}** · {company}\n"
                            "{wage} per day · {shifts} × {hours} h · {slots} open",
                            title=title,
                            company=company,
                            wage=self.info.fmt(wage),
                            shifts=shifts,
                            hours=hours,
                            slots=slots,
                        )
                    ],
                    self.do(f"take.{job_id}", tr("Apply"), style=SUCCESS),
                )
            )
        if not shown:
            parts.append(
                rcrd.TextDisplay(
                    tr(
                        "Nobody is hiring right now. Companies post their jobs from their own page."
                    )
                )
            )
        pager = self._pager("openings", index, len(rows) > (index + 1) * PAGE_SIZE)
        if pager:
            parts.append(rcrd.ActionRow(pager))
        return parts

    # -- market

    async def market(self, good: str = "", index: str = "0") -> Parts:
        page = int(index)
        goods = await catalog.get_goods(self.s)
        start = page * PAGE_SIZE
        rows = await market.list_offers(
            self.s, self.info.id, good or None, start + PAGE_SIZE + 1
        )
        shown, more = rows[start : start + PAGE_SIZE], len(rows) > start + PAGE_SIZE
        citizen_id = await self.citizen_id()
        managed = {
            company.id
            for company in await companies.managed_companies(
                self.s, self.info, citizen_id, self.user_id
            )
        }
        sellers = await self._company_names(
            offer.seller_id
            for offer in shown
            if offer.seller_kind is AccountKind.COMPANY
        )
        parts: Parts = [
            rcrd.TextDisplay(tr("## 🛒 Market\nThe cheapest offers are first.")),
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        f"eco:pick:{self.user_id}:market",
                        [
                            rcrd.SelectOption(tr("All goods"), "all", default=not good),
                            *(
                                rcrd.SelectOption(
                                    item.name[:100], key, default=key == good
                                )
                                for key, item in list(goods.items())[:24]
                            ),
                        ],
                        placeholder=tr("Filter by good"),
                    )
                ]
            ),
            rcrd.Separator(),
        ]
        for offer in shown:
            company = offer.seller_kind is AccountKind.COMPANY
            mine = (
                offer.seller_id in managed if company else offer.seller_id == citizen_id
            )
            seller = (
                sellers.get(offer.seller_id, tr("a company"))
                if company
                else tr("a player")
            )
            parts.append(
                rcrd.Section(
                    [
                        tr(
                            "**{good}** · {price} each\n"
                            "{quantity:,} left · sold by {seller}{export}",
                            good=offer.good_name,
                            price=self.info.fmt(offer.unit_price),
                            quantity=offer.quantity,
                            seller=tr("you") if mine and not company else seller,
                            export=tr(" · 🌍 exported") if offer.international else "",
                        )
                    ],
                    self.do(f"cancel.{offer.id}", tr("Take back"))
                    if mine
                    else self.do(f"buy.{offer.id}", tr("Buy"), style=SUCCESS),
                )
            )
        if not shown:
            parts.append(rcrd.TextDisplay(tr("Nothing is for sale here yet.")))
        parts.append(
            rcrd.ActionRow(
                [
                    self.do("sell", tr("Sell goods"), "🏷️", style=PRIMARY),
                    self.go("imports", tr("Other countries"), "🌍"),
                    *self._pager(f"market.{good}", page, more),
                ]
            )
        )
        return parts

    async def _company_names(self, ids: Iterable[int]) -> dict[int, str]:
        rows = await self.s.execute(
            select(Company.id, Company.name).where(Company.id.in_(set(ids)))
        )
        return {company_id: name for company_id, name in rows}

    async def imports(self, index: int = 0) -> Parts:
        start = index * PAGE_SIZE
        rows = await trade.list_foreign_offers(self.s, self.info, start + PAGE_SIZE + 1)
        rules = await self.eco.rules(self.s, self.info)
        freight = float(rules["trade.import_freight_rate"] * 100)
        parts: Parts = [
            rcrd.TextDisplay(
                tr(
                    "## 🌍 Goods from other countries\n"
                    "Prices are in your currency. Transport adds {freight:g}%, and there may be tariffs.",
                    freight=freight,
                )
            ),
            rcrd.Separator(),
        ]
        for offer_id, _, name, quantity, price, origin in rows[
            start : start + PAGE_SIZE
        ]:
            parts.append(
                rcrd.Section(
                    [
                        tr(
                            "**{good}** · ≈{price} each\n"
                            "{quantity:,} left · from {country}",
                            good=name,
                            price=self.info.fmt(price),
                            quantity=quantity,
                            country=origin,
                        )
                    ],
                    self.do(f"import.{offer_id}", tr("Import"), style=SUCCESS),
                )
            )
        if len(rows) <= start:
            parts.append(
                rcrd.TextDisplay(tr("No country is exporting goods right now."))
            )
        parts.append(
            rcrd.ActionRow(
                [
                    self.go("market", tr("Back to the market"), slot="back"),
                    *self._pager("imports", index, len(rows) > start + PAGE_SIZE),
                ]
            )
        )
        return parts

    # -- companies

    async def companies(self, view: str = "mine", index: str = "0") -> Parts:
        page = int(index)
        rows = await companies.list_companies(self.s, self.info)
        if view == "mine":
            citizen_id = await self.citizen_id()
            partner = (
                await companies.list_companies(self.s, self.info, citizen_id)
                if citizen_id is not None
                else []
            )
            known = {row[0] for row in partner}
            rows = partner + [
                row
                for row in rows
                if self.is_government
                and row[3] == CompanyType.PUBLIC
                and row[0] not in known
            ]
        sectors = await catalog.get_sectors(self.s)
        start = page * PAGE_SIZE
        parts: Parts = [
            rcrd.TextDisplay(
                tr("## 🏭 Your companies")
                if view == "mine"
                else tr("## 🏭 All companies")
            ),
            rcrd.Separator(),
        ]
        for company_id, name, sector, kind, balance in rows[start : start + PAGE_SIZE]:
            parts.append(
                rcrd.Section(
                    [
                        f"**{name}** · {self.info.fmt(balance)}\n{sectors[sector].name} · {tr_value(kind)}"
                    ],
                    self.go(f"company.{company_id}", tr("Open")),
                )
            )
        if not rows:
            parts.append(
                rcrd.TextDisplay(
                    tr(
                        "You have no companies yet. A company produces goods that you can sell."
                    )
                    if view == "mine"
                    else tr("There are no companies yet.")
                )
            )
        parts.append(
            rcrd.ActionRow(
                [
                    self.do("create", tr("Start a company"), "➕", style=PRIMARY),
                    self.go("companies.all", tr("Browse all"), slot="view")
                    if view == "mine"
                    else self.go("companies.mine", tr("Only mine"), slot="view"),
                    *self._pager(
                        f"companies.{view}", page, len(rows) > start + PAGE_SIZE
                    ),
                ]
            )
        )
        return parts

    async def company(self, company_id: int) -> Parts:
        info, cycle = self.info, self.info.cycle_now()
        company = await companies.get_company(self.s, info, company_id)
        citizen_id = await self.citizen_id()
        rules = await self.eco.rules(self.s, info)
        sectors = await catalog.get_sectors(self.s)
        stock = await inventory.listing(self.s, AccountKind.COMPANY, company.id)
        capacity = await production.max_runs(self.s, rules, info, company.id)
        used = await production.runs_used(self.s, company.id, cycle)
        workers = (
            await self.s.execute(
                select(func.count())
                .select_from(Employment)
                .where(Employment.company_id == company.id, Employment.active.is_(True))
            )
        ).scalar_one()
        balance = await Ledger.balance(self.s, company.account_id)
        public = company.company_type is CompanyType.PUBLIC
        manages = self.is_government if public else citizen_id in company.controllers
        goods = "\n".join(f"{quantity:,} × {name}" for _, name, quantity in stock)
        parts: Parts = [
            rcrd.TextDisplay(
                tr(
                    "## {company}\n"
                    "{sector} · {type} company\n"
                    "# {balance}\n"
                    "-# Company money",
                    company=company.name,
                    sector=sectors[company.sector].name,
                    type=tr_value(company.company_type),
                    balance=info.fmt(balance),
                )
            ),
            rcrd.Separator(),
            rcrd.TextDisplay(
                tr(
                    "**Production today**\n"
                    "{bar} {used} of {capacity} batches\n"
                    "**Workers**\n"
                    "{workers}\n"
                    "**Stock**\n"
                    "{stock}",
                    bar=_bar(used, capacity),
                    used=used,
                    capacity=capacity,
                    workers=workers,
                    stock=goods or tr("Empty"),
                )
            ),
        ]
        if manages and not workers:
            parts.append(
                rcrd.TextDisplay(
                    tr("-# 💡 Every worker raises how much you can produce.")
                )
            )
        if manages:
            extra = [
                rcrd.MenuActionItem(
                    label,
                    custom_id=f"eco:do:{self.user_id}:body:{action}.{company.id}",
                    description=description,
                )
                for action, label, description, shown in (
                    (
                        "fund",
                        tr("Fund from the treasury"),
                        tr("Give public money to this company"),
                        public,
                    ),
                    (
                        "withdraw",
                        tr("Withdraw money"),
                        tr("Move it to the treasury")
                        if public
                        else tr("Move it to yourself"),
                        public or company.holders <= 1,
                    ),
                    (
                        "dividend",
                        tr("Pay dividends"),
                        tr("Share money between the owners"),
                        not public,
                    ),
                )
                if shown
            ]
            parts.append(
                rcrd.ActionRow(
                    [
                        self.do(
                            f"produce.{company.id}",
                            tr("Produce"),
                            "⚙️",
                            style=PRIMARY,
                            disabled=used >= capacity,
                        ),
                        self.do(
                            f"sell.{company.id}",
                            tr("Sell goods"),
                            "🏷️",
                            disabled=not stock,
                        ),
                        self.do(f"hire.{company.id}", tr("Hire"), "📢"),
                        self.do(f"deposit.{company.id}", tr("Add money"), "💰"),
                        rcrd.OverflowMenu([rcrd.OverflowMenuGroup(extra)]),
                    ]
                )
            )
        elif public:
            parts.append(
                rcrd.ActionRow([self.do(f"deposit.{company.id}", tr("Donate"), "💰")])
            )
        return parts

    # -- country

    async def country(self) -> Parts:
        info = self.info
        citizens = (
            await self.s.execute(
                select(func.count())
                .select_from(Citizen)
                .where(Citizen.country_id == info.id, Citizen.active.is_(True))
            )
        ).scalar_one()
        treasury = await Ledger.balance(self.s, info.treasury_id)
        supply = await Ledger.supply(self.s, info.currency_id)
        leader = (
            f"<@{info.representative_id}>" if info.representative_id else tr("Nobody")
        )
        sectors = await catalog.get_sectors(self.s)
        unlocked = await countries.unlocked_sectors(self.s, info.id)
        points = await government.development_points(self.s, info.id)
        projects = (
            await self.s.execute(
                select(ProjectType.name, Project.status)
                .join(ProjectType, ProjectType.id == Project.project_type_id)
                .where(Project.country_id == info.id)
            )
        ).all()
        last = await stats.latest_snapshot(self.s, info.id)
        if last is None:
            figures = tr("The first figures appear when the day ends.")
        else:
            figures = tr(
                "**Production (GDP)** {gdp} ({growth:+.1f}%)\n"
                "**Price changes** {inflation:+.1f}%\n"
                "**Unemployment** {unemployment:.1f}% · {employed} of {population} employed\n"
                "**Exports** {exports} · **Imports** {imports}\n"
                "**Tax revenue** {taxes} · **Debt** {debt}",
                gdp=info.fmt(last.gdp),
                growth=last.gdp_growth_pct,
                inflation=last.inflation_pct,
                unemployment=last.unemployment_pct,
                employed=last.employed,
                population=last.population,
                exports=info.fmt(last.exports),
                imports=info.fmt(last.imports),
                taxes=info.fmt(last.tax_revenue),
                debt=info.fmt(last.debt),
            )
        development = tr(
            "**Open sectors** {sectors}\n"
            "**Development points** {points}\n"
            "**Projects** {projects}",
            sectors=", ".join(
                item.name for key, item in sectors.items() if key in unlocked
            ),
            points=points,
            projects=", ".join(
                f"{tr(name)} ({tr_value(status)})" for name, status in projects
            )
            or tr("None"),
        )
        parts: Parts = [
            rcrd.TextDisplay(
                tr(
                    "## 🏛️ {country}\n"
                    "**Leader** {leader} ({system})\n"
                    "**Citizens** {citizens}\n"
                    "**Treasury** {treasury}\n"
                    "**Money in circulation** {supply} {code}",
                    country=info.name,
                    leader=leader,
                    system=tr_value(info.government_type),
                    citizens=citizens,
                    treasury=info.fmt(treasury),
                    supply=info.fmt(supply),
                    code=info.code,
                )
            ),
            rcrd.Collapsible(
                [
                    rcrd.CollapsibleItem(
                        tr("Economic figures"),
                        [figures],
                        description=tr("Day {day}", day=last.cycle + 1)
                        if last
                        else None,
                    ),
                    rcrd.CollapsibleItem(tr("Development"), [development]),
                ]
            ),
        ]
        row = [
            self.go("votes", tr("Votes"), "🗳️", style=PRIMARY),
            self.go("rules", tr("Rules"), "📜"),
            button("open", self.user_id, "sectors", tr("Sectors"), "🗺️"),
        ]
        if (
            info.government_type is GovernmentType.APPOINTED
            and await self.eco.can_administer(self.source)
        ):
            row.append(self.do("appoint", tr("Choose a leader"), "👑"))
        return [*parts, rcrd.ActionRow(row)]

    async def rules(self) -> Parts:
        rules = await self.eco.rules(self.s, self.info)
        groups: dict[str, list[str]] = {}
        options = []
        for key, spec in rules.specs.items():
            value = describe(spec, rules[key], self.info.fmt)
            groups.setdefault(key.split(".")[0], []).append(
                f"{spec.description}: **{value[:80]}**"
            )
            options.append(
                rcrd.SelectOption(
                    spec.description[:100],
                    key,
                    description=tr("Now: {value}", value=value)[:100],
                )
            )
        parts: Parts = [
            rcrd.TextDisplay(tr("## 📜 Rules\nOpen a topic to see its rules.")),
            rcrd.Collapsible(
                [
                    rcrd.CollapsibleItem(
                        tr(RULE_GROUPS.get(group, group.title())), ["\n".join(lines)]
                    )
                    for group, lines in list(groups.items())[:10]
                ]
            ),
        ]
        if self.is_government:
            parts.append(
                rcrd.ActionRow(
                    [
                        rcrd.StringSelect(
                            f"eco:pick:{self.user_id}:rule",
                            options[:25],
                            placeholder=tr("Change a rule"),
                        )
                    ]
                )
            )
        else:
            parts.append(rcrd.TextDisplay(tr("-# Only the leader can change them.")))
        return parts

    async def votes(self) -> Parts:
        info = self.info
        election = (
            await self.s.execute(
                select(Election).where(
                    Election.country_id == info.id,
                    Election.status == ElectionStatus.OPEN,
                )
            )
        ).scalar_one_or_none()
        parts: Parts = [rcrd.TextDisplay(tr("## 🗳️ Votes"))]
        if election is None:
            parts.append(rcrd.TextDisplay(tr("There is no election right now.")))
        else:
            candidates = list(
                (
                    await self.s.execute(
                        select(Citizen.discord_id)
                        .join(Candidate, Candidate.citizen_id == Citizen.id)
                        .where(Candidate.election_id == election.id)
                        .limit(50)
                    )
                ).scalars()
            )
            _, end = info.cycle_bounds(election.ends_cycle)
            parts.append(
                rcrd.TextDisplay(
                    tr(
                        "**Election for leader** · ends {end}\nCandidates: ",
                        end=_when(end),
                    )
                    + (
                        ", ".join(f"<@{user}>" for user in candidates)
                        or tr("nobody yet")
                    )
                )
            )
            if candidates:
                parts.append(
                    rcrd.ActionRow(
                        [
                            rcrd.UserSelect(
                                f"eco:pick:{self.user_id}:candidate",
                                placeholder=tr("Vote for a candidate"),
                            )
                        ]
                    )
                )
            if self.user_id not in candidates:
                parts.append(
                    rcrd.ActionRow([self.do("candidate", tr("Run for leader"), "🙋")])
                )
        proposals = (
            await self.s.execute(
                select(Proposal.id, Proposal.title, Proposal.ends_cycle)
                .where(
                    Proposal.country_id == info.id,
                    Proposal.status == ProposalStatus.OPEN,
                )
                .order_by(Proposal.id)
                .limit(4)
            )
        ).all()
        parts.append(rcrd.Separator())
        if not proposals:
            parts.append(rcrd.TextDisplay(tr("There are no referendums right now.")))
        for proposal_id, title, ends in proposals:
            _, end = info.cycle_bounds(ends)
            parts += [
                rcrd.TextDisplay(
                    tr(
                        "**{title}**\nReferendum · ends {end}",
                        title=title,
                        end=_when(end),
                    )
                ),
                rcrd.ActionRow(
                    [
                        self.go(f"ballot.yes.{proposal_id}", tr("In favor"), "👍"),
                        self.go(f"ballot.no.{proposal_id}", tr("Against"), "👎"),
                    ]
                ),
            ]
        return parts

    async def ballot(self, choice: str, target: str) -> Parts:
        """Ask for confirmation, because votes cannot be changed."""
        if choice == "for":
            question = tr("Vote for <@{user}>?", user=int(target))
        else:
            title = (
                await self.s.execute(
                    select(Proposal.title).where(
                        Proposal.id == int(target), Proposal.country_id == self.info.id
                    )
                )
            ).scalar_one_or_none()
            if title is None:
                raise InvalidInput(tr("That referendum does not exist."))
            question = tr(
                "Vote {side} “{title}”?",
                side=tr("in favor of") if choice == "yes" else tr("against"),
                title=title,
            )
        return [
            rcrd.TextDisplay(
                tr(
                    "## 🗳️ Confirm your vote\n"
                    "{question}\n"
                    "-# You cannot change it later.",
                    question=question,
                )
            ),
            rcrd.ActionRow(
                [
                    self.do(f"vote.{choice}.{target}", tr("Vote"), style=SUCCESS),
                    self.go("votes", tr("Back")),
                ]
            ),
        ]


async def _setup_page(eco: Economy, source: Source) -> Parts:
    assert source.author is not None
    text = tr(
        "## 💠 Economy\n"
        "Turn this server into a country with its own money, jobs, companies and market."
    )
    if not await eco.can_administer(source):
        return [
            rcrd.TextDisplay(
                tr(
                    "{text}\n\nAsk someone who can manage the server to set it up.",
                    text=text,
                )
            )
        ]
    return [
        rcrd.TextDisplay(
            tr("{text}\n\nYou only need a name and a currency.", text=text)
        ),
        rcrd.ActionRow(
            [
                button(
                    "do", source.author.id, "found", tr("Set it up"), "🏛️", style=PRIMARY
                )
            ]
        ),
    ]


def _welcome_page(owner: int, info: CountryInfo) -> Parts:
    return [
        rcrd.TextDisplay(
            tr(
                "## 👋 Welcome to {country}\n"
                "Join to work, start companies and trade with {code} ({symbol}). It is free.",
                country=info.name,
                code=info.code,
                symbol=info.symbol,
            )
        ),
        rcrd.ActionRow(
            [
                button("do", owner, "join", tr("Join"), "👋", style=PRIMARY),
                button("open", owner, "guide", tr("How it works"), "📖"),
            ]
        ),
    ]


async def render(
    eco: Economy, source: Source, page: str = "home", notice: str | None = None
) -> list[rcrd.MessageComponent]:
    """Build a page of the menu for the user.

    ``page`` is the name of a page, followed by its arguments: ``market.wheat.2``. ``notice`` is the
    result of an action, which is shown above the page.
    """
    assert source.author is not None
    name, *arguments = page.split(".")
    owner = source.author.id
    tabs: list[rcrd.MessageComponent] = []
    try:
        async with eco.session(source) as session:
            info = await eco.country(session, source)
            pages = Pages(eco, source, session, info)
            try:
                body = await _build(pages, name, arguments)
            except NotCitizen:
                body = _welcome_page(owner, info)
        selected = PARENTS.get(name, name)
        tabs.append(
            rcrd.ActionRow(
                [
                    button(
                        "go",
                        owner,
                        tab,
                        tr(label),
                        emoji,
                        slot="tab",
                        # The tab stays usable in the pages below it, to go back.
                        disabled=tab == name,
                        style=PRIMARY
                        if tab == selected
                        else rcrd.ButtonStyle.SECONDARY,
                    )
                    for tab, label, emoji in TABS
                ]
            )
        )
    except NoEconomy:
        body = await _setup_page(eco, source)
    result: list[rcrd.MessageComponent] = []
    if notice is not None:
        result.append(rcrd.Container([notice[:1000]], accent_color=ACCENT_COLOR))
    return [*result, rcrd.Container(body, accent_color=ACCENT_COLOR), *tabs]


async def _build(pages: Pages, name: str, arguments: Sequence[str]) -> Parts:
    simple: dict[str, Callable[..., Awaitable[Parts]]] = {
        "home": pages.home,
        "history": pages.history,
        "jobs": pages.jobs,
        "market": pages.market,
        "companies": pages.companies,
        "country": pages.country,
        "rules": pages.rules,
        "votes": pages.votes,
        "ballot": pages.ballot,
    }
    if name in simple:
        return await simple[name](*arguments)
    numbered: dict[str, Callable[..., Awaitable[Parts]]] = {
        "openings": pages.openings,
        "imports": pages.imports,
        "company": pages.company,
        "quit": pages.quit,
    }
    if name in numbered:
        return await numbered[name](*map(int, arguments))
    raise InvalidInput(tr("That page does not exist anymore."))


async def open_page(eco: Economy, ctx: Context, page: str = "home") -> None:
    """Respond to a command with a page of the menu. Only the user sees it if a slash command was used."""
    await ctx.respond(
        components=await render(eco, ctx, page),
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        ephemeral=True,
    )
