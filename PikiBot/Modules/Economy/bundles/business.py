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
from ..core.ledger import Ledger
from ..core.models import Citizen, Share
from ..domain import catalog, companies, countries, government, inventory, production
from .base import EcoBundle, matching_choices, reply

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

    @group("company", "Companies and employment", fallback="mine")
    async def company(self, ctx: Context) -> None:
        """List companies where you are a partner."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            rows = await companies.list_companies(s, info, cid)
        await reply(
            ctx,
            "\n".join(
                f"`#{i}` **{n}** ({sec}, {t}) — balance {info.fmt(bal)}"
                for i, n, sec, t, bal in rows
            )
            or "You do not own any companies. Use `company create`.",
        )

    @company.duet(name="all", description="All companies in the country")
    async def all_companies(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await companies.list_companies(s, info)
        await reply(
            ctx,
            "\n".join(f"`#{i}` **{n}** ({sec}, {t})" for i, n, sec, t, _ in rows)
            or "There are no companies yet.",
        )

    @company.duet(
        name="create", description="Found a company (private, cooperative, or public)"
    )
    async def create(
        self, ctx: Context, name: str, sector: str, company_type: str = "private"
    ) -> None:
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
        await reply(ctx, f"🏭 Founded company `#{new_id}`: “{name}”.")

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
            current, ((value.title(), value) for value in COMPANY_TYPES)
        )

    @company.duet(name="deposit", description="Deposit money into a company")
    async def deposit(self, ctx: Context, company_id: int, amount: str) -> None:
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
        await reply(ctx, f"✅ Deposited {info.fmt(value)} into “{comp.name}”.")

    @company.duet(
        name="withdraw",
        description="Withdraw money (sole owner, or the treasury for a public company)",
    )
    async def withdraw(self, ctx: Context, company_id: int, amount: str) -> None:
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
        await reply(ctx, f"✅ Withdrew {info.fmt(value)} from “{comp.name}”.")

    @company.duet(
        name="dividend",
        description="Distribute dividends among shareholders according to their shares",
    )
    async def dividend(self, ctx: Context, company_id: int, amount: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            value = info.parse(amount)
            n = await companies.pay_dividends(
                s, info, comp, value, self.eco.key(ctx, "div"), ctx.author.id
            )
        await reply(ctx, f"💸 Distributed {info.fmt(value)} among {n} shareholders.")

    @company.group("shares")
    async def shares_group(self, ctx: Context) -> None:
        """View company shareholders, or manage share ownership."""
        await reply(
            ctx,
            "Use `company shares list` to view shareholders, or `company shares transfer` to transfer shares.",
        )

    @shares_group.duet(
        name="list", description="View a company’s shareholders and shares"
    )
    async def shares_list(self, ctx: Context, company_id: int) -> None:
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
            f"**{comp.name}** ({comp.company_type})\n"
            + (
                "\n".join(f"<@{d}>: {q}" for d, q in rows)
                or "No shareholders (public company)."
            ),
        )

    @shares_group.duet(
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
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            me, _ = await self.actor(s, info, ctx)
            to, _ = await countries.get_citizen(s, info, member.id)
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
            f"✅ Transferred {quantity} shares of “{comp.name}” to {member.display_name}.",
        )

    @company.group("coop")
    async def coop_group(self, ctx: Context) -> None:
        await reply(ctx, "Use `company coop add` to invite a partner.")

    @coop_group.duet(name="add", description="Invite a partner to your cooperative")
    async def coop_add(
        self, ctx: Context, company_id: int, member: rcrd.Member
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            me, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, me, ctx.author.id)
            new, _ = await countries.get_citizen(s, info, member.id)
            await companies.coop_add_member(s, comp, new)
        await reply(ctx, f"🤝 {member.display_name} is now a partner in “{comp.name}”.")

    @company.duet(name="info", description="Company cash, inventory, and capacity")
    async def info_cmd(self, ctx: Context, company_id: int) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rules = await self.eco.rules(s, info)
            comp = await companies.get_company(s, info, company_id)
            stock = await inventory.listing(s, "company", comp.id)
            cap = await production.max_runs(s, rules, info, comp.id)
            used = await production.runs_used(s, comp.id, info.cycle_now())
            msg = (
                f"🏭 **{comp.name}** ({comp.sector}, {comp.company_type}) · {comp.holders} shareholder(s)\n"
                f"Balance: {info.fmt(await Ledger.balance(s, comp.account_id))} · Production {used}/{cap}\n"
                f"Insalerio: {', '.join(f'{q}× {n}' for _, n, q in stock) or 'empty'}"
            )
        await reply(ctx, msg)

    @company.duet(name="recipes", description="Production recipes")
    async def recipes(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            recipes = await catalog.get_recipes(s)
        await reply(
            ctx,
            "\n".join(
                f"`{r.key}` ({r.sector}) {dict(r.inputs) or '∅'} → {dict(r.outputs)}"
                for r in recipes.values()
            ),
        )

    @company.duet(name="produce", description="Run a production recipe")
    async def produce(
        self, ctx: Context, company_id: int, recipe: str, runs: int = 1
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            msg = await production.produce(
                s, info, await self.eco.rules(s, info), comp, recipe, runs
            )
        await reply(ctx, f"⚙️ {msg}")

    @produce.autocomplete("recipe")
    async def recipe_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "recipes")

    @company.group("job", "Manage jobs and employment")
    async def job_group(self, ctx: Context) -> None:
        await reply(ctx, "Use a job subcommand: list, post, take, quit, or work.")

    @job_group.duet(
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
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            comp = await companies.get_company(s, info, company_id)
            companies.assert_can_manage(info, comp, cid, ctx.author.id)
            job = await companies.post_job(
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
            f"📢 Job opening `#{job}`: {shifts} shift(s) of {hours} h per cycle; wages are paid at closing when requirements are met.",
        )

    async def _company_id_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current)

    for _command in (
        deposit,
        withdraw,
        dividend,
        shares_list,
        share_transfer,
        coop_add,
        info_cmd,
        produce,
        job_post,
    ):
        _command.autocomplete("company_id")(_company_id_autocomplete)
    del _command

    @job_group.duet(name="list", description="List open job offers")
    async def jobs(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await companies.list_jobs(s, info)
        await reply(
            ctx,
            "\n".join(
                f"`#{i}` {t} at **{c}** — {info.fmt(w)}/cycle · {sh}×{h} h · {sl} opening(s)"
                for i, t, c, w, sh, h, sl in rows
            )
            or "There are no open job offers.",
        )

    @job_group.duet(name="take", description="Accept a job offer")
    async def job_take(self, ctx: Context, job_id: int) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            title = await companies.take_job(
                s, info, await self.eco.rules(s, info), cid, job_id
            )
        await reply(
            ctx,
            f"🤝 Hired as “{title}”. Record your shifts with `company job work` each cycle.",
        )

    @job_group.duet(
        name="work",
        description="Record one shift per active job, subject to per-cycle limits",
    )
    async def work(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            rules = await self.eco.rules(s, info)
            last_work = await self.fetch_work_cooldown(
                s, info.id, cid, info.guild_id, ctx.author.id
            )
            result = await companies.register_shift(
                s, info, rules, cid, info.cycle_now(), last_work
            )
        if result.last_worked_at is not None and result.cooldown is not None:
            self._work_cooldown_timestamps[(info.guild_id, ctx.author.id)] = (
                result.last_worked_at,
                result.cooldown,
            )
        lines = result.lines
        if lines:
            lines.extend(
                (
                    "",
                    f"Limits per day: {rules['labor.max_shifts_per_cycle']} shifts / {rules['labor.max_hours_per_cycle']} work hours, leaving at least 5 hours free.",
                    "Wait for your shift time to pass before recording another shift.",
                    "Wages are paid automatically when the cycle closes, after you complete the required shifts.",
                )
            )
        await reply(
            ctx,
            "\n".join(lines)
            or "You have no active jobs. Find one with `company job list`.",
        )

    @job_group.duet(name="quit", description="Quit a job (job ID)")
    async def job_quit(self, ctx: Context, employment_id: int) -> None:
        if employment_id <= 0:
            raise InvalidInput("Invalid ID.")
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await companies.quit_job(s, cid, employment_id)
        await reply(ctx, "✅ You have quit the job.")
