"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal

import msgspec
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.dbutil import bigsum
from ..core.enums import AccountKind, LedgerEntryKind, LoanStatus
from ..core.errors import EconomyError, InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import Loan
from ..core.money import quantize
from ..core.rules import Rules
from ..core.settings import EconomySettings
from .countries import CountryInfo

__all__ = (
    "Assessment",
    "Quote",
    "assess",
    "capitalize",
    "compute_rate",
    "process_installments",
    "quote",
    "repay",
    "request_loan",
    "restructure",
)


class Assessment(msgspec.Struct, frozen=True):
    limit: int
    outstanding: int
    available: int
    reserve: int
    blocked: str | None


class Quote(msgspec.Struct, frozen=True):
    amount: int
    installments: int
    rate: Decimal
    first_payment: int
    total_interest_estimate: int


async def reserve_account(session: AsyncSession, info: CountryInfo) -> int:
    return await Ledger.ensure_account(
        session,
        country_id=info.id,
        currency_id=info.currency_id,
        owner_kind=AccountKind.BANK,
        owner_id=info.currency_id,
    )


async def capitalize(
    session: AsyncSession,
    info: CountryInfo,
    amount: int,
    actor_id: int,
    key: str | None,
) -> None:
    """Bank initial capitalization through explicit production"""
    acc = await reserve_account(session, info)
    await Ledger.post(
        session,
        LedgerEntryKind.MINT,
        [
            Leg(
                amount,
                LedgerEntryKind.MINT,
                None,
                acc,
                "bank",
                info.currency_id,
                "capitalization",
            )
        ],
        key=key,
        actor_id=actor_id,
    )


def compute_rate(
    settings: EconomySettings, utilization: Decimal, missed_history: int
) -> Decimal:
    """Tax per cycle: base + prime risk based off credit usage and history"""
    utilization = min(max(utilization, Decimal(0)), Decimal(1))
    return (
        settings.loan_base_rate
        + settings.loan_risk_premium * utilization
        + Decimal("0.005") * min(missed_history, 6)
    )


async def assess(
    session: AsyncSession, settings: EconomySettings, info: CountryInfo, cycle: int
) -> Assessment:
    """Credit limit = multiplier × recent revenue (economic activity only, not member count)."""
    start, _ = info.cycle_bounds(cycle - settings.credit_window_cycles)
    _, end = info.cycle_bounds(cycle)
    revenue = await Ledger.sum_entries(
        session,
        info.currency_id,
        [LedgerEntryKind.TAX, LedgerEntryKind.TARIFF],
        start,
        end,
        to_account=info.treasury_id,
    )
    outstanding = (
        await session.execute(
            select(bigsum(Loan.outstanding)).where(
                Loan.country_id == info.id, Loan.status == LoanStatus.ACTIVE
            )
        )
    ).scalar_one()
    defaulted = (
        await session.execute(
            select(func.count())
            .select_from(Loan)
            .where(Loan.country_id == info.id, Loan.status == LoanStatus.DEFAULTED)
        )
    ).scalar_one()
    reserve = await Ledger.balance(session, await reserve_account(session, info))
    limit = quantize(Decimal(revenue) * settings.credit_multiplier)
    cap = quantize(Decimal(reserve) * settings.loan_reserve_cap)
    available = max(min(limit - outstanding, cap), 0)
    blocked = (
        tr("There are defaulted loans; no new credit can be issued.")
        if defaulted
        else None
    )
    return Assessment(limit, outstanding, 0 if blocked else available, reserve, blocked)


async def quote(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    amount: int,
    installments: int,
    cycle: int,
) -> Quote:
    if not 1 <= installments <= settings.loan_max_installments:
        raise InvalidInput(
            tr(
                "The number of installments must be between 1 and {limit}.",
                limit=settings.loan_max_installments,
            )
        )
    a = await assess(session, settings, info, cycle)
    if a.blocked:
        raise PermissionDenied(a.blocked)
    if amount > a.available:
        raise PermissionDenied(
            tr(
                "Maximum amount currently available: {available} (credit limit: {limit}, outstanding debt: {debt}).",
                available=info.fmt(a.available),
                limit=info.fmt(a.limit),
                debt=info.fmt(a.outstanding),
            )
        )
    missed = (
        await session.execute(
            select(func.coalesce(func.sum(Loan.total_missed), 0)).where(
                Loan.country_id == info.id
            )
        )
    ).scalar_one()
    rate = compute_rate(
        settings, Decimal(a.outstanding + amount) / Decimal(max(a.limit, 1)), missed
    )
    first = -(-amount // installments) + quantize(Decimal(amount) * rate)
    # Estimate total interest using linear principal repayment.
    est = quantize(Decimal(amount) * rate * Decimal(installments + 1) / 2)
    return Quote(amount, installments, rate, first, est)


async def request_loan(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    amount: int,
    installments: int,
    cycle: int,
    actor_id: int,
    key: str,
) -> Quote:
    q = await quote(session, settings, info, amount, installments, cycle)
    res = await Ledger.post(
        session,
        LedgerEntryKind.LOAN_DISBURSEMENT,
        [
            Leg(
                amount,
                LedgerEntryKind.LOAN_DISBURSEMENT,
                await reserve_account(session, info),
                info.treasury_id,
                "loan",
            )
        ],
        key=key,
        actor_id=actor_id,
    )
    if res.created:
        session.add(
            Loan(
                country_id=info.id,
                currency_id=info.currency_id,
                principal=amount,
                outstanding=amount,
                rate=q.rate,
                installments=installments,
                created_cycle=cycle,
                next_due_cycle=cycle + 1,
            )
        )
        await session.flush()
    return q


async def repay(
    session: AsyncSession,
    info: CountryInfo,
    loan_id: int,
    amount: int,
    actor_id: int,
    key: str,
) -> int:
    """Repay principal early. Return the remaining principal balance."""
    loan = (
        await session.execute(
            select(Loan).where(Loan.id == loan_id, Loan.country_id == info.id)
        )
    ).scalar_one_or_none()
    if loan is None or LoanStatus(loan.status) is not LoanStatus.ACTIVE:
        raise NotFound(tr("Loan not found or inactive."))
    amount = min(amount, loan.outstanding)
    res = await Ledger.post(
        session,
        LedgerEntryKind.LOAN_REPAYMENT,
        [
            Leg(
                amount,
                LedgerEntryKind.LOAN_REPAYMENT,
                info.treasury_id,
                await reserve_account(session, info),
                "loan",
                loan.id,
            )
        ],
        key=key,
        actor_id=actor_id,
    )
    if res.created:
        loan.outstanding -= amount
        if loan.outstanding == 0:
            loan.status = LoanStatus.REPAID.value
    return loan.outstanding


async def process_installments(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    rules: Rules,
    cycle: int,
) -> int:
    """Collect due installments. If funds are unavailable, record a default; never create money to repay debt."""
    loans = (
        (
            await session.execute(
                select(Loan).where(
                    Loan.country_id == info.id,
                    Loan.status == LoanStatus.ACTIVE,
                    Loan.next_due_cycle <= cycle,
                )
            )
        )
        .scalars()
        .all()
    )
    reserve = await reserve_account(session, info)
    done = await _garnish_defaults(session, info, rules, reserve, cycle)
    for loan in loans:
        remaining = loan.installments - loan.paid_installments
        principal_part = min(-(-loan.outstanding // remaining), loan.outstanding)
        interest = quantize(Decimal(loan.outstanding) * loan.rate)
        legs = [
            Leg(
                principal_part,
                LedgerEntryKind.LOAN_REPAYMENT,
                info.treasury_id,
                reserve,
                "loan",
                loan.id,
            )
        ]
        if interest > 0:
            legs.append(
                Leg(
                    interest,
                    LedgerEntryKind.INTEREST,
                    info.treasury_id,
                    reserve,
                    "loan",
                    loan.id,
                )
            )
        try:
            async with session.begin_nested():
                res = await Ledger.post(
                    session,
                    LedgerEntryKind.LOAN_INSTALLMENT,
                    legs,
                    key=f"loan:{loan.id}:{cycle}",
                )
        except EconomyError:
            loan.missed += 1
            loan.total_missed += 1
            if loan.missed >= settings.loan_default_after_missed:
                loan.status = LoanStatus.DEFAULTED.value
            continue
        if res.created:
            loan.outstanding -= principal_part
            loan.interest_paid += interest
            loan.paid_installments += 1
            loan.missed = 0
            loan.next_due_cycle = cycle + 1
            if loan.outstanding == 0 or loan.paid_installments >= loan.installments:
                loan.status = LoanStatus.REPAID.value
            done += 1
    return done


async def _garnish_defaults(
    session: AsyncSession, info: CountryInfo, rules: Rules, reserve: int, cycle: int
) -> int:
    """Explicit recovery: allocate a share of cycle revenue to defaulted debts without creating money."""
    rate = rules["bank.garnish_rate"]
    if rate <= 0:
        return 0
    start, end = info.cycle_bounds(cycle)
    revenue = await Ledger.sum_entries(
        session,
        info.currency_id,
        [LedgerEntryKind.TAX, LedgerEntryKind.TARIFF],
        start,
        end,
        to_account=info.treasury_id,
    )
    budget = quantize(Decimal(revenue) * rate)
    recovered = 0
    defaulted = (
        (
            await session.execute(
                select(Loan)
                .where(Loan.country_id == info.id, Loan.status == LoanStatus.DEFAULTED)
                .order_by(Loan.id)
            )
        )
        .scalars()
        .all()
    )
    for loan in defaulted:
        pay = min(
            budget,
            loan.outstanding,
            max(await Ledger.balance(session, info.treasury_id), 0),
        )
        if pay <= 0:
            continue
        try:
            async with session.begin_nested():
                res = await Ledger.post(
                    session,
                    LedgerEntryKind.LOAN_RECOVERY,
                    [
                        Leg(
                            pay,
                            LedgerEntryKind.LOAN_REPAYMENT,
                            info.treasury_id,
                            reserve,
                            "loan",
                            loan.id,
                            "recovery",
                        )
                    ],
                    key=f"loan:{loan.id}:recover:{cycle}",
                )
        except EconomyError:
            continue
        if res.created:
            loan.outstanding -= pay
            budget -= pay
            recovered += 1
            if loan.outstanding == 0:
                loan.status = LoanStatus.REPAID.value
    return recovered


async def restructure(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    loan_id: int,
    new_installments: int,
    cycle: int,
) -> Decimal:
    """Restructure a *defaulted* loan once, with new installments and a higher rate; reopen the loan's credit."""
    loan = (
        await session.execute(
            select(Loan).where(Loan.id == loan_id, Loan.country_id == info.id)
        )
    ).scalar_one_or_none()
    if loan is None or LoanStatus(loan.status) is not LoanStatus.DEFAULTED:
        raise NotFound(tr("Only defaulted loans can be restructured."))
    if loan.restructured >= 1:
        raise PermissionDenied(tr("This loan has already been restructured once."))
    if not 1 <= new_installments <= settings.loan_max_installments:
        raise InvalidInput(
            tr(
                "The number of installments must be between 1 and {limit}.",
                limit=settings.loan_max_installments,
            )
        )
    loan.status, loan.missed, loan.restructured = LoanStatus.ACTIVE.value, 0, 1
    loan.installments = loan.paid_installments + new_installments
    loan.rate = loan.rate + settings.loan_restructure_penalty
    loan.next_due_cycle = cycle + 1
    return loan.rate
