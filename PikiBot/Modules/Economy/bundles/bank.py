"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import rcrd
from rcrd.commands import Choice
from sqlalchemy import select

from PikiBot.API import Context, group

from ..core.enums import LoanStatus
from ..core.models import Loan
from ..domain import bank, government
from .base import (
    COMPONENTS_V2,
    EcoBundle,
    button,
    economy_card,
    matching_id_choices,
    quiet,
    reply,
)


class BankBundle(EcoBundle, name="InterserverBank"):
    """Cross-server bank: lends to countries, with reserves and debts stored in each server's database."""

    @group("bank", "Cross-server banking", fallback="status")
    async def bank(self, ctx: Context) -> None:
        """Show your country's borrowing capacity."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            a = await bank.assess(s, self.eco.settings, info, info.cycle_now())
            msg = (
                f"# {info.fmt(a.available)}\n-# Available to borrow with `bank loan`\n"
                f"**Debt** {info.fmt(a.outstanding)}\n**Credit limit** {info.fmt(a.limit)}\n"
                f"**Bank reserves** {info.fmt(a.reserve)}"
                + (f"\n⚠️ {a.blocked}" if a.blocked else "")
            )
        await reply(ctx, msg, title="🏦 Bank", page=("country", "Open country"))

    @bank.duet(
        name="loan", description="See the terms of a loan, and accept them (leader)"
    )
    async def loan(self, ctx: Context, amount: str, installments: int) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            q = await bank.quote(
                s,
                self.eco.settings,
                info,
                info.parse(amount),
                installments,
                info.cycle_now(),
            )
        card = economy_card(
            f"# {info.fmt(q.amount)}\n"
            f"**Payments** {q.installments}, one per day\n"
            f"**First payment** ≈ {info.fmt(q.first_payment)}\n"
            f"**Interest** {q.rate * 100:.2f}% per day, ≈ {info.fmt(q.total_interest_estimate)} in total\n"
            "-# After several missed payments, new loans are blocked and part of the revenue pays the debt.",
            title="🏦 Loan terms",
        )
        leader = info.representative_id == ctx.author.id
        accept = button(
            "do",
            ctx.author.id,
            f"loan.{q.amount}.{q.installments}",
            "Accept the loan" if leader else "Only the leader can accept",
            style=rcrd.ButtonStyle.SUCCESS,
            disabled=not leader,
        )
        await ctx.respond(
            components=[*card, rcrd.ActionRow([accept])], flags=COMPONENTS_V2
        )

    @bank.duet(name="loans", description="Loans for your country")
    async def loans(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (
                await s.execute(
                    select(
                        Loan.id,
                        Loan.outstanding,
                        Loan.status,
                        Loan.paid_installments,
                        Loan.installments,
                        Loan.next_due_cycle,
                    ).where(Loan.country_id == info.id)
                )
            ).all()
            lines = [
                f"**Loan #{i}** · {info.fmt(o)} left · {st}\n{p} of {n} payments made"
                + (f" · next on day {d + 1}" if st != LoanStatus.REPAID else "")
                for i, o, st, p, n, d in rows
            ]
        await reply(
            ctx, "\n".join(lines) or "The country has no loans.", title="🏦 Loans"
        )

    @bank.duet(name="repay", description="Repay principal early (government)")
    async def repay(self, ctx: Context, loan_id: int, amount: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            left = await bank.repay(
                s,
                info,
                loan_id,
                info.parse(amount),
                ctx.author.id,
                self.eco.key(ctx, "repay"),
            )
        await reply(ctx, f"✅ Principal outstanding: {info.fmt(left)}")

    @bank.duet(
        name="restructure",
        description="Restructure a defaulted loan once with new installments and an increased rate (government)",
    )
    async def restructure(self, ctx: Context, loan_id: int, installments: int) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            rate = await bank.restructure(
                s, self.eco.settings, info, loan_id, installments, info.cycle_now()
            )
        await reply(
            ctx,
            f"✅ Loan restructured: {installments} new installments at {rate * 100:.2f}% per cycle.",
        )

    @quiet
    async def _loan_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            rows = await s.execute(
                select(Loan.id, Loan.outstanding, Loan.status).where(
                    Loan.country_id == info.id, Loan.status != LoanStatus.REPAID
                )
            )
        return matching_id_choices(
            current,
            (
                (f"Loan #{i} · {info.fmt(outstanding)} left · {status}", i)
                for i, outstanding, status in rows
            ),
        )

    repay.autocomplete("loan_id")(_loan_autocomplete)
    restructure.autocomplete("loan_id")(_loan_autocomplete)

    @bank.duet(
        name="capitalize",
        description="Capitalize bank reserves in this country's currency (bot owner)",
    )
    async def capitalize(self, ctx: Context, amount: str) -> None:
        await self.eco.require_owner(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            value = info.parse(amount)
            await bank.capitalize(
                s, info, value, ctx.author.id, self.eco.key(ctx, "cap")
            )
        await reply(
            ctx,
            f"🏦 Bank reserves capitalized by {info.fmt(value)} (issuance recorded in the ledger).",
        )
