"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import msgspec
import rcrd
from rcrd.commands import Choice
from sqlalchemy import func, select

from PikiBot.API import Context, Database, group

from ..core.enums import LedgerEntryKind
from ..core.errors import InvalidInput
from ..core.ledger import Ledger, Leg
from ..core.models import Citizen, Company, Employment, FraudFlag
from ..domain import countries, stats
from .base import COMPONENTS_V2, EcoBundle, matching_choices, reply
from .guide import EconomyGuide, GuideControls


class CitizenBundle(GuideControls, EcoBundle, name="Economy"):
    """Citizenship, accounts, statistics, and rankings."""

    @rcrd.listen("GUILD_MEMBER_REMOVE")
    async def on_member_remove(self, member: rcrd.GuildUser) -> None:
        """Suspend a citizen's participation when they leave the server, preserving their account and property."""
        from ..core.models import Country

        async with Database.acquire() as s:
            cid = (
                await s.execute(
                    select(Country.id).where(Country.guild_id == member.guild_id)
                )
            ).scalar_one_or_none()
            if cid is not None:
                await countries.deactivate_citizen(s, cid, member.user.id)

    @group("eco", "Server economy", fallback="info")
    async def eco_group(self, ctx: Context) -> None:
        """Show an economic summary of the country."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            last = await stats.latest_snapshot(s, info.id)
            citizens = (
                await s.execute(
                    select(func.count())
                    .select_from(Citizen)
                    .where(Citizen.country_id == info.id, Citizen.active.is_(True))
                )
            ).scalar_one()
            companies = (
                await s.execute(
                    select(func.count())
                    .select_from(Company)
                    .where(Company.country_id == info.id, Company.active.is_(True))
                )
            ).scalar_one()
            employed = (
                await s.execute(
                    select(func.count(func.distinct(Employment.citizen_id)))
                    .join(Company, Company.id == Employment.company_id)
                    .where(Company.country_id == info.id, Employment.active.is_(True))
                )
            ).scalar_one()
            msg = (
                f"🏛️ **{info.name}** — {info.code} ({info.symbol}) · {info.cycle_seconds // 3600} h cycle · current cycle {info.cycle_now()}\n"
                f"Government: {info.government_type} · Citizens: {citizens} · Companies: {companies} · Employed: {employed}\n"
                f"Money supply: {info.fmt(await Ledger.supply(s, info.currency_id))} · Treasury: {info.fmt(await Ledger.balance(s, info.treasury_id))}"
            )
            if last:
                msg += (
                    f"\n📊 Cycle {last.cycle}: GDP {info.fmt(last.gdp)} ({last.gdp_growth_pct:+.2f}%) · inflation {last.inflation_pct:+.2f}% · "
                    f"unemployment {last.unemployment_pct:.1f}% · purchasing power {last.purchasing_power:.1f}"
                )
        await reply(ctx, msg)

    @eco_group.duet(name="found", description="Found this server's economy (admin)")
    async def found(
        self,
        ctx: Context,
        name: str,
        code: str,
        symbol: str,
        decimals: int = 2,
        cycle_hours: int = 24,
        currency_name: str | None = None,
    ) -> None:
        """Found the country: set its name, currency code (e.g. PKB), symbol, decimal places, and immutable cycle length in hours."""
        await self.eco.require_admin(ctx)
        if ctx.guild_id is None:
            raise InvalidInput("This command can only be used in a server.")
        code = code.upper()
        async with self.eco.session(ctx) as s:
            info = await countries.found_country(
                s,
                self.eco.settings,
                guild_id=ctx.guild_id,
                name=name,
                code=code,
                symbol=symbol,
                decimals=decimals,
                currency_name=currency_name or code,
                cycle_hours=cycle_hours,
            )
            msg = (
                f"✅ **{info.name}** is ready with {info.code} ({info.symbol}) and a {cycle_hours}-hour cycle.\n"
                f"The treasury starts with {info.fmt(self.eco.settings.starting_treasury_major * 10**info.decimals)}. "
                "Next: `eco join`, `gov representative`, then use the treasury to fund a public company and create jobs."
            )
        await reply(ctx, msg)

    @eco_group.duet(name="join", description="Register (or rejoin) as a citizen")
    async def join(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await countries.register_citizen(
                s, info, await self.eco.rules(s, info), ctx.author.id
            )
        await reply(
            ctx,
            "✅ You are now a citizen. Find a job with `company job list` or start a company with `company create`.",
        )

    @eco_group.duet(
        name="guide",
        description="Interactive handbook: citizens, jobs, companies, and trade",
    )
    async def guide(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rules = await self.eco.rules(s, info)
            guide = EconomyGuide(
                ctx.author.id,
                cycle_hours=info.cycle_seconds // 3600,
                max_shifts=rules["labor.max_shifts_per_cycle"],
                max_hours=rules["labor.max_hours_per_cycle"],
                max_shift_hours=rules["labor.max_hours_per_shift"],
                starting_funds=info.fmt(
                    self.eco.settings.starting_treasury_major * 10**info.decimals
                ),
            )
        await ctx.respond(
            components=guide.render(), flags=COMPONENTS_V2, ephemeral=True
        )

    @eco_group.duet(name="balance", description="Check your balance")
    async def balance(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, acc = await self.actor(s, info, ctx)
            msg = f"💰 Balance: **{info.fmt(await Ledger.balance(s, acc))}**"
        await reply(ctx, msg)

    @eco_group.duet(name="history", description="View your latest transactions")
    async def history(self, ctx: Context, limit: int = 10) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, acc = await self.actor(s, info, ctx)
            rows = await Ledger.history(s, acc, max(1, min(limit, 20)))
            lines = [
                f"`#{r.id}` {r.created_at:%d/%m %H:%M} {r.kind:<10} {info.fmt(r.signed_amount):>14} {r.memo or ''}"
                for r in rows
            ]
        await reply(
            ctx,
            "📜 **Transactions**\n"
            + ("\n".join(lines) if lines else "No transactions yet."),
        )

    @eco_group.duet(name="pay", description="Transfer money to another citizen")
    async def pay(
        self, ctx: Context, member: rcrd.Member, amount: str, memo: str = ""
    ) -> None:
        if member.id == ctx.author.id:
            raise InvalidInput("You cannot send money to yourself.")
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, src = await self.actor(s, info, ctx)
            _, dst = await countries.get_citizen(s, info, member.id)
            value = info.parse(amount)
            await Ledger.post(
                s,
                LedgerEntryKind.TRANSFER,
                [Leg(value, LedgerEntryKind.TRANSFER, src, dst, memo=memo or None)],
                key=self.eco.key(ctx, "pay"),
                actor_id=ctx.author.id,
            )
            msg = f"✅ Sent {info.fmt(value)} to {member.display_name}."
        await reply(ctx, msg)

    @eco_group.duet(
        name="mint",
        description="Issue money to the treasury (admin; limited per cycle)",
    )
    async def mint(self, ctx: Context, amount: str, reason: str = "issuance") -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            value = info.parse(amount)
            await countries.mint(
                s,
                self.eco.settings,
                info,
                amount=value,
                actor_id=ctx.author.id,
                reason=reason,
                unlimited=await self.bot.is_owner(ctx.author),
                key=self.eco.key(ctx, "mint"),
            )
            msg = f"🏦 Issued {info.fmt(value)} to the treasury. Reason: {reason}"
        await reply(ctx, msg)

    @eco_group.duet(
        name="audit", description="Reconcile account balances with the ledger (admin)"
    )
    async def audit(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            problems = await Ledger.reconcile(s, info.currency_id)
        await reply(
            ctx,
            "✅ Ledger is balanced."
            if not problems
            else "⚠️ Discrepancies:\n" + "\n".join(problems[:15]),
        )

    @eco_group.duet(
        name="stats", description="Show indicators for the last closed cycle"
    )
    async def stats_cmd(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            d = await stats.latest_snapshot(s, info.id)
            if not d:
                raise InvalidInput(
                    "No closed cycles with statistics are available yet."
                )
            f = info.fmt
            msg = (
                f"📊 **Cycle {d.cycle}** (simulated values)\n"
                f"GDP {f(d.gdp)} ({d.gdp_growth_pct:+.2f}%) · productivity {f(d.productivity)}/employee · {d.diversity} goods\n"
                f"Prices: index {d.price_index:.2f} · inflation {d.inflation_pct:+.2f}% · purchasing power {d.purchasing_power:.1f}\n"
                f"Employment: {d.employed}/{d.population} · unemployment {d.unemployment_pct:.1f}%\n"
                f"Trade: domestic {f(d.domestic_volume)} · exports {f(d.exports)} · imports {f(d.imports)}\n"
                f"Finances: treasury {f(d.treasury)} · debt {f(d.debt)} · tax revenue {f(d.tax_revenue)} · money supply {f(d.supply)}"
            )
        await reply(ctx, msg)

    @eco_group.duet(name="ranking", description="Rank countries by a selected metric")
    async def ranking(self, ctx: Context, criterion: str = "gdp") -> None:
        async with self.eco.session(ctx) as s:
            rows = await stats.ranking(s, criterion)
        title = stats.RANKINGS[criterion][0]
        lines = [
            f"{i}. **{n}** ({c}) — {v:,.2f}" for i, (n, c, v) in enumerate(rows, 1)
        ]
        await reply(
            ctx,
            f"🏆 **{title}**\n"
            + ("\n".join(lines) or "There is no data yet.")
            + f"\nMetrics: {', '.join(stats.RANKINGS)}",
        )

    @ranking.autocomplete("criterion")
    async def ranking_criterion_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            ((f"{key}: {value[0]}", key) for key, value in stats.RANKINGS.items()),
        )

    @eco_group.duet(
        name="diagnostics",
        description="Wealth inequality, concentration, and money velocity (admin)",
    )
    async def diagnostics(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            d = await stats.diagnostics(s, info)
        await reply(
            ctx,
            f"🩺 Citizens: {d['citizens']} · Gini: {d['gini']} · Top 10% own {d['top10_share'] * 100:.1f}% · money velocity: {d['money_velocity']} · supply: {info.fmt(d['supply'])}",
        )

    @eco_group.duet(
        name="flags", description="Unreviewed flags for possible abuse (admin)"
    )
    async def flags(self, ctx: Context, limit: int = 10) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (
                await s.execute(
                    select(
                        FraudFlag.id, FraudFlag.cycle, FraudFlag.kind, FraudFlag.detail
                    )
                    .where(
                        FraudFlag.country_id == info.id, FraudFlag.reviewed.is_(False)
                    )
                    .order_by(FraudFlag.id.desc())
                    .limit(min(limit, 20))
                )
            ).all()
        await reply(
            ctx,
            "\n".join(
                f"`#{i}` cycle {c} {k}: {msgspec.to_builtins(d)}" for i, c, k, d in rows
            )
            or "No unreviewed flags.",
        )
