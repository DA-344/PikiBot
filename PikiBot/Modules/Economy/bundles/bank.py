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
from ..core.i18n import N_, tr, tr_value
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


class BankBundle(EcoBundle, name="Bank"):
    """Cross-server bank: lends to countries, with reserves and debts stored in each server's database."""

    @group("bank", "Loans for the country", fallback="status")
    async def bank(self, ctx: Context) -> None:
        """Show your country's borrowing capacity."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            a = await bank.assess(s, self.eco.settings, info, info.cycle_now())
            msg = tr(
                "# {available}\n"
                "-# Available to borrow with `eco bank loan`\n"
                "**Debt** {debt}\n"
                "**Credit limit** {limit}\n"
                "**Bank reserves** {reserves}",
                available=info.fmt(a.available),
                debt=info.fmt(a.outstanding),
                limit=info.fmt(a.limit),
                reserves=info.fmt(a.reserve),
            ) + (f"\n⚠️ {a.blocked}" if a.blocked else "")
        await reply(ctx, msg, title=tr("🏦 Bank"), page=("country", N_("Open country")))

    @bank.duet(
        name="loan", description="See the terms of a loan, and accept them (leader)"
    )
    async def loan(self, ctx: Context, amount: str, installments: int) -> None:
        """
        Parameters
        ----------
        amount:
            How much to borrow
        installments:
            How many payments
        """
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
            tr(
                "# {amount}\n"
                "**Payments** {payments}, one per day\n"
                "**First payment** ≈ {first}\n"
                "**Interest** {rate:.2f}% per day, ≈ {total} in total\n"
                "-# After several missed payments, new loans are blocked and part of the revenue pays the debt.",
                amount=info.fmt(q.amount),
                payments=q.installments,
                first=info.fmt(q.first_payment),
                rate=q.rate * 100,
                total=info.fmt(q.total_interest_estimate),
            ),
            title=tr("🏦 Loan terms"),
        )
        leader = info.representative_id == ctx.author.id
        accept = button(
            "do",
            ctx.author.id,
            f"loan.{q.amount}.{q.installments}",
            tr("Accept the loan") if leader else tr("Only the leader can accept"),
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
                tr(
                    "**Loan #{id}** · {left} left · {status}\n"
                    "{paid} of {total} payments made",
                    id=i,
                    left=info.fmt(o),
                    status=tr_value(st),
                    paid=p,
                    total=n,
                )
                + (
                    tr(" · next on day {day}", day=d + 1)
                    if st != LoanStatus.REPAID
                    else ""
                )
                for i, o, st, p, n, d in rows
            ]
        await reply(
            ctx,
            "\n".join(lines) or tr("The country has no loans."),
            title=tr("🏦 Loans"),
        )

    @bank.duet(name="repay", description="Pay part of a loan early (leader)")
    async def repay(self, ctx: Context, loan_id: int, amount: str) -> None:
        """
        Parameters
        ----------
        loan_id:
            The ID of the loan
        amount:
            How much to pay
        """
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
        await reply(ctx, tr("✅ Principal outstanding: {left}", left=info.fmt(left)))

    @bank.duet(
        name="restructure",
        description="Give a defaulted loan new payments with a higher rate, only once (leader)",
    )
    async def restructure(self, ctx: Context, loan_id: int, installments: int) -> None:
        """
        Parameters
        ----------
        loan_id:
            The ID of the loan
        installments:
            How many new payments
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            rate = await bank.restructure(
                s, self.eco.settings, info, loan_id, installments, info.cycle_now()
            )
        await reply(
            ctx,
            tr(
                "✅ Loan restructured: {installments} new installments at {rate:.2f}% per cycle.",
                installments=installments,
                rate=rate * 100,
            ),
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
                (
                    tr(
                        "Loan #{id} · {left} left · {status}",
                        id=i,
                        left=info.fmt(outstanding),
                        status=tr_value(status),
                    ),
                    i,
                )
                for i, outstanding, status in rows
            ),
        )

    repay.autocomplete("loan_id")(_loan_autocomplete)
    restructure.autocomplete("loan_id")(_loan_autocomplete)
