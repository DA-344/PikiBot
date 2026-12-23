"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from sqlalchemy import select

from PikiBot.API import Context, group

from ..core.models import Loan
from ..domain import bank, government
from .base import EcoBundle, reply


class BankBundle(EcoBundle, name="InterserverBank"):
    """Cross-server bank: lends to countries, with reserves and debts stored in each server's database."""

    @group("bank", "Cross-server banking", fallback="status")
    async def bank(self, ctx: Context) -> None:
        """Show your country's borrowing capacity."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            a = await bank.assess(s, self.eco.settings, info, info.cycle_now())
            msg = (
                f"🏦 Credit limit: {info.fmt(a.limit)} · outstanding debt: {info.fmt(a.outstanding)} · "
                f"currently available: {info.fmt(a.available)} · bank reserves: {info.fmt(a.reserve)}"
                + (f"\n⚠️ {a.blocked}" if a.blocked else "")
            )
        await reply(ctx, msg)

    @bank.duet(name="quote", description="Loan terms before acceptance")
    async def quote(self, ctx: Context, amount: str, installments: int) -> None:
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
            msg = (
                f"📄 Loan of {info.fmt(q.amount)} over {q.installments} cycles at {q.rate * 100:.2f}% per cycle on the outstanding balance.\n"
                f"First payment ≈ {info.fmt(q.first_payment)} · estimated total interest ≈ {info.fmt(q.total_interest_estimate)}.\n"
                "Missed payments are recorded as defaults. After several defaults, the loan enters *default* status: new credit is blocked, "
                "and a share of revenue is allocated to the debt (`bank.garnish_rate` decree). The loan can be restructured once."
            )
        await reply(ctx, msg)

    @bank.duet(
        name="loan",
        description="Apply for a loan (government); set confirm=True after reviewing the quote",
    )
    async def loan(
        self, ctx: Context, amount: str, installments: int, confirm: bool = False
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            value = info.parse(amount)
            if not confirm:
                q = await bank.quote(
                    s, self.eco.settings, info, value, installments, info.cycle_now()
                )
                msg = f"Terms: {q.rate * 100:.2f}% per cycle; first payment ≈ {info.fmt(q.first_payment)}. Repeat the command with `confirm: True` to accept."
            else:
                q = await bank.request_loan(
                    s,
                    self.eco.settings,
                    info,
                    value,
                    installments,
                    info.cycle_now(),
                    ctx.author.id,
                    self.eco.key(ctx, "loan"),
                )
                msg = f"✅ Loan of {info.fmt(value)} approved at {q.rate * 100:.2f}% per cycle."
        await reply(ctx, msg)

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
                f"`#{i}` outstanding {info.fmt(o)} — {st}, instalments {p}/{n}, next cycle {d}"
                for i, o, st, p, n, d in rows
            ]
        await reply(ctx, "\n".join(lines) or "No loans.")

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
