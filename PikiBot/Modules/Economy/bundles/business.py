"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import rcrd
from rcrd.commands import Choice
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Context, Database, group

from ..core.catalog import COMPANY_TYPES
from ..core.enums import CompanyType
from ..core.errors import InvalidInput
from ..core.i18n import N_, tr, tr_value
from ..core.models import Citizen, Share
from ..domain import catalog, companies, government, production
from .base import (
    EcoBundle,
    Source,
    matching_choices,
    matching_id_choices,
    private,
    quiet,
    reply,
)
from .panels import open_page

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from ..core.runtime import Economy

_log = logging.getLogger(__name__)


class BusinessBundle(EcoBundle, name="Business"):
    """Companies, ownership shares, production, and the labor market."""

    def __init__(self, bot: Bot, economy: Economy) -> None:
        super().__init__(bot, economy)
        self._work_cooldown_timestamps: dict[
            tuple[int, int], tuple[datetime, timedelta]
        ] = {}
        self._work_cooldown_loader: asyncio.Task[None] | None = None

    def start(self) -> None:
        # rcrd's bundles do not have load and unload hooks, so setup and teardown call these.
        self._work_cooldown_loader = asyncio.create_task(self._load_work_cooldowns())

    async def stop(self) -> None:
        if self._work_cooldown_loader is not None:
            self._work_cooldown_loader.cancel()
            try:
                await self._work_cooldown_loader
            except asyncio.CancelledError:
                pass

    async def _load_work_cooldowns(self) -> None:
        for _ in range(240):
            if Database.is_initialized():
                break
            await asyncio.sleep(0.5)
        else:
            return

        try:
            async with Database.acquire() as session:
                saved = await companies.list_work_cooldowns(session)
        except Exception:
            _log.exception("Could not load saved work cooldowns")
            return
        for key, value in saved.items():
            current = self._work_cooldown_timestamps.get(key)
            if current is None or current[0] < value[0]:
                self._work_cooldown_timestamps[key] = value

    async def fetch_work_cooldown(
        self,
        session: AsyncSession,
        country_id: int,
        citizen_id: int,
        guild_id: int,
        discord_id: int,
    ) -> tuple[datetime, timedelta] | None:
        """Read from the in-memory cache first, then fetch the persisted cooldown on a cache miss."""
        key = (guild_id, discord_id)
        if key in self._work_cooldown_timestamps:
            return self._work_cooldown_timestamps[key]
        saved = await companies.work_cooldown(session, country_id, citizen_id)
        if saved is not None:
            last_worked_at, duration = saved
            if last_worked_at.tzinfo is None:
                last_worked_at = last_worked_at.replace(tzinfo=UTC)
            saved = (last_worked_at, duration)
            self._work_cooldown_timestamps[key] = saved
        return saved

    @group("company", "Companies: money, production and partners", fallback="mine")
    @private
    async def company(self, ctx: Context) -> None:
        """Your companies, with buttons to produce, hire, sell and manage their money."""
        await open_page(self.eco, ctx, "companies")

    @company.duet(name="all", description="All companies in the country")
    @private
    async def all_companies(self, ctx: Context) -> None:
        await open_page(self.eco, ctx, "companies.all")

    @company.duet(
        name="create", description="Found a company (private, cooperative, or public)"
    )
    async def create(
        self, ctx: Context, name: str, sector: str, company_type: str = "private"
    ) -> None:
        """
        Parameters
        ----------
        name:
            The name of the company
        sector:
            What the company works in
        company_type:
            Private, cooperative or public (leader only)
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rules = await self.eco.rules(s, info)
            if CompanyType(company_type) is CompanyType.PUBLIC:
                government.assert_government(info, ctx.author.id)
                cid = acc = None
            else:
                cid, acc = await self.actor(s, info, ctx)
            new_id = await companies.create_company(
                s,
                info,
                rules,
                citizen_id=cid,
                citizen_account=acc,
                name=name,
                sector=sector,
                company_type=company_type,
                key=self.eco.key(ctx, "mk"),
            )
        await reply(
            ctx,
            tr("🎉 **{name}** is ready.", name=name),
            page=(f"company.{new_id}", N_("Open company")),
        )

    @create.autocomplete("sector")
    async def create_sector_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.sector_choices(interaction, current)

    @create.autocomplete("company_type")
    async def create_type_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current, ((tr_value(value), value) for value in COMPANY_TYPES)
        )

    @company.duet(name="deposit", description="Deposit money into a company")
    async def deposit(self, ctx: Context, company_id: int, amount: str) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        amount:
            How much to deposit
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, acc = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            if comp.company_type is not CompanyType.PUBLIC:
                companies.assert_can_manage(info, comp, cid, ctx.author.id)
            value = info.parse(amount)
            await companies.deposit(
                s, comp, acc, value, self.eco.key(ctx, "dep"), ctx.author.id
            )
        await reply(
            ctx,
            tr(
                "✅ Deposited {amount} into “{company}”.",
                amount=info.fmt(value),
                company=comp.name,
            ),
            page=(f"company.{company_id}", N_("Open company")),
        )

    @company.duet(
        name="withdraw",
        description="Withdraw money (sole owner, or the treasury for a public company)",
    )
    async def withdraw(self, ctx: Context, company_id: int, amount: str) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        amount:
            How much to withdraw
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, acc = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            value = info.parse(amount)
            await companies.withdraw(
                s,
                comp,
                info.treasury_id if comp.company_type is CompanyType.PUBLIC else acc,
                value,
                self.eco.key(ctx, "wd"),
                ctx.author.id,
            )
        await reply(
            ctx,
            tr(
                "✅ Withdrew {amount} from “{company}”.",
                amount=info.fmt(value),
                company=comp.name,
            ),
            page=(f"company.{company_id}", N_("Open company")),
        )

    @company.duet(
        name="fund", description="Fund a public company from the treasury (leader)"
    )
    async def fund(self, ctx: Context, company_id: int, *, amount: str) -> None:
        """
        Parameters
        ----------
        company_id:
            The public company or its ID
        amount:
            How much to transfer
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            company = await companies.get_company(s, info, company_id)
            value = info.parse(amount)
            await government.fund_company(
                s, info, company, value, self.eco.key(ctx, "fund"), ctx.author.id
            )
        await reply(
            ctx,
            tr(
                "✅ Transferred {amount} from the treasury to “{company}”.",
                amount=info.fmt(value),
                company=company.name,
            ),
        )

    @company.duet(
        name="dividend",
        description="Distribute dividends among shareholders according to their shares",
    )
    async def dividend(self, ctx: Context, company_id: int, amount: str) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        amount:
            The total to distribute
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            value = info.parse(amount)
            n = await companies.pay_dividends(
                s, info, comp, value, self.eco.key(ctx, "div"), ctx.author.id
            )
        await reply(
            ctx,
            tr(
                "💸 Distributed {amount} among {count} shareholders.",
                amount=info.fmt(value),
                count=n,
            ),
        )

    @company.group("shares", "Who owns every company", fallback="list")
    async def shares(self, ctx: Context, company_id: int) -> None:
        """See who owns a company, and how many shares they have.

        Parameters
        ----------
        company_id:
            The company or its ID
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            comp = await companies.get_company(s, info, company_id)
            rows = (
                await s.execute(
                    select(Citizen.discord_id, Share.quantity)
                    .join(Citizen, Citizen.id == Share.citizen_id)
                    .where(Share.company_id == comp.id, Share.quantity > 0)
                    .order_by(Share.quantity.desc())
                )
            ).all()
        await reply(
            ctx,
            f"**{comp.name}** ({tr_value(comp.company_type)})\n"
            + (
                "\n".join(f"<@{d}>: {q}" for d, q in rows)
                or tr("No shareholders (public company).")
            ),
        )

    @shares.duet(
        name="transfer",
        description="Sell shares in a private company to another citizen",
    )
    async def share_transfer(
        self,
        ctx: Context,
        company_id: int,
        member: rcrd.Member,
        quantity: int,
        price: str = "0",
    ) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        member:
            Who receives the shares
        quantity:
            How many shares
        price:
            The total price (default: free)
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            me, _ = await self.actor(s, info, ctx)
            to, _ = await self.other_citizen(s, info, member)
            comp = await companies.get_company(s, info, company_id)
            amount = 0 if price in ("0", "") else info.parse(price)
            await companies.transfer_shares(
                s,
                info,
                comp,
                from_citizen=me,
                to_citizen=to,
                quantity=quantity,
                price=amount,
                key=self.eco.key(ctx, "sh"),
                actor=ctx.author.id,
            )
        await reply(
            ctx,
            tr(
                "✅ Transferred {quantity} shares of “{company}” to {member}.",
                quantity=quantity,
                company=comp.name,
                member=member.display_name,
            ),
        )

    @company.duet(name="partner", description="Add a partner to your cooperative")
    async def partner(self, ctx: Context, company_id: int, member: rcrd.Member) -> None:
        """
        Parameters
        ----------
        company_id:
            The cooperative or its ID
        member:
            Who becomes a partner
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            me, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, me, ctx.author.id)
            new, _ = await self.other_citizen(s, info, member)
            await companies.coop_add_member(s, comp, new)
        await reply(
            ctx,
            tr(
                "🤝 {member} is now a partner in “{company}”.",
                member=member.display_name,
                company=comp.name,
            ),
        )

    @company.duet(name="info", description="Company cash, inventory, and capacity")
    @private
    async def info_cmd(self, ctx: Context, company_id: int) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        """
        await open_page(self.eco, ctx, f"company.{company_id}")

    @company.duet(name="recipes", description="Production recipes")
    async def recipes(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            recipes = await catalog.get_recipes(s)
            goods = await catalog.get_goods(s)
            sectors = await catalog.get_sectors(s)

        def items(values: dict[str, int]) -> str:
            return " + ".join(f"{n} {goods[key].name}" for key, n in values.items())

        by_sector: dict[str, list[str]] = {}
        for recipe in recipes.values():
            made = items(recipe.outputs)
            by_sector.setdefault(sectors[recipe.sector].name, []).append(
                f"**{recipe.name}** · {items(recipe.inputs) + ' → ' if recipe.inputs else ''}{made}"
            )
        await reply(
            ctx,
            "\n".join(
                f"### {sector}\n" + "\n".join(lines)
                for sector, lines in by_sector.items()
            ),
            title=tr("⚙️ Recipes"),
            page=("companies", N_("Open companies")),
        )

    @company.duet(name="produce", description="Run a production recipe")
    async def produce(
        self, ctx: Context, company_id: int, recipe: str, runs: int = 1
    ) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        recipe:
            A recipe of its sector
        runs:
            How many times, up to 100
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            msg = await production.produce(
                s, info, await self.eco.rules(s, info), comp, recipe, runs
            )
        await reply(ctx, f"⚙️ {msg}", page=(f"company.{company_id}", N_("Open company")))

    @produce.autocomplete("recipe")
    async def recipe_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "recipes")

    @company.group("job", "Find a job and work", fallback="mine")
    @private
    async def job(self, ctx: Context) -> None:
        """Your jobs, with buttons to work and to find another one."""
        await open_page(self.eco, ctx, "jobs")

    @job.duet(
        name="post",
        description="List a job opening (wage per cycle, shifts, and hours per shift)",
    )
    async def job_post(
        self,
        ctx: Context,
        company_id: int,
        title: str,
        wage: str,
        shifts: int = 1,
        hours: int = 4,
        slots: int = 1,
    ) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        title:
            The name of the job
        wage:
            Pay per day
        shifts:
            Shifts per day
        hours:
            Hours per shift
        slots:
            How many people to hire, up to 50
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            await companies.post_job(
                s,
                info,
                await self.eco.rules(s, info),
                comp,
                title=title,
                wage=info.parse(wage),
                shifts=shifts,
                hours=hours,
                slots=slots,
            )
        await reply(
            ctx,
            tr(
                "📢 **{title}** is open: {wage} per day for {shifts} × {hours} h. Wages are paid when the day ends.",
                title=title,
                wage=info.fmt(info.parse(wage)),
                shifts=shifts,
                hours=hours,
            ),
            page=("openings", N_("See open jobs")),
        )

    async def _company_id_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current)

    for _command in (
        deposit,
        withdraw,
        fund,
        dividend,
        shares,
        share_transfer,
        partner,
        info_cmd,
        produce,
        job_post,
    ):
        _command.autocomplete("company_id")(_company_id_autocomplete)
    del _command

    @job.duet(name="list", description="List open job offers")
    @private
    async def jobs(self, ctx: Context) -> None:
        await open_page(self.eco, ctx, "openings")

    @job.duet(name="take", description="Accept a job offer")
    async def job_take(self, ctx: Context, job_id: int) -> None:
        """
        Parameters
        ----------
        job_id:
            The job offer or its ID
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            title = await companies.take_job(
                s, info, await self.eco.rules(s, info), cid, job_id
            )
        await reply(
            ctx,
            tr(
                "🤝 You got the job: **{title}**. Work your shifts every day to get paid.",
                title=title,
            ),
            page=("jobs", N_("Start working")),
        )

    @job_take.autocomplete("job_id")
    @quiet
    async def job_id_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            rows = await companies.list_jobs(s, info)
        return matching_id_choices(
            current,
            (
                (
                    tr(
                        "{title} at {company} · {wage} per day",
                        title=title,
                        company=company,
                        wage=info.fmt(wage),
                    ),
                    job_id,
                )
                for job_id, title, company, wage, *_ in rows
            ),
        )

    @job.duet(
        name="work",
        description="Record one shift per active job, subject to per-cycle limits",
    )
    async def work(self, ctx: Context) -> None:
        lines = await self.record_shift(ctx)
        await reply(ctx, "\n".join(lines), page=("jobs", N_("See my jobs")))

    async def record_shift(self, source: Source) -> list[str]:
        """Record a shift for the user, and return the lines that explain the result."""
        assert source.author is not None
        async with self.eco.session(source) as s:
            info = await self.eco.country(s, source)
            cid, _ = await self.actor(s, info, source)
            last_work = await self.fetch_work_cooldown(
                s, info.id, cid, info.guild_id, source.author.id
            )
            result = await companies.register_shift(
                s,
                info,
                await self.eco.rules(s, info),
                cid,
                info.cycle_now(),
                last_work,
            )
        if not result.lines:
            raise InvalidInput(
                tr("You do not have a job yet. Find one with `company job list`.")
            )
        lines = result.lines
        if result.last_worked_at is not None and result.cooldown is not None:
            self._work_cooldown_timestamps[(info.guild_id, source.author.id)] = (
                result.last_worked_at,
                result.cooldown,
            )
            end = int((result.last_worked_at + result.cooldown).timestamp())
            lines.append(
                tr(
                    "-# This shift ends <t:{end}:R>. You are paid when the day ends.",
                    end=end,
                )
            )
        return lines

    @job.duet(name="quit", description="Quit a job (job ID)")
    async def job_quit(self, ctx: Context, employment_id: int) -> None:
        """
        Parameters
        ----------
        employment_id:
            The job or its ID
        """
        if employment_id <= 0:
            raise InvalidInput(tr("Invalid ID."))
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await companies.quit_job(s, cid, employment_id)
        await reply(ctx, tr("✅ You have quit the job."))

    @job_quit.autocomplete("employment_id")
    @quiet
    async def employment_id_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            cid, _ = await self.actor(s, info, interaction)
            jobs = await companies.list_employment(
                s, await self.eco.rules(s, info), cid, info.cycle_now()
            )
        return matching_id_choices(current, ((job.company, job.id) for job in jobs))
