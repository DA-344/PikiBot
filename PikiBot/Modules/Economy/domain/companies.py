"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import ceil

import msgspec
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.catalog import COMPANY_TYPES
from ..core.dbutil import bigsum, insert_unique
from ..core.enums import AccountKind, CompanyType, LedgerEntryKind, PolicyScope
from ..core.errors import EconomyError, InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import (
    Citizen,
    CogsEntry,
    Company,
    CompanyPeriod,
    Country,
    Employment,
    JobOffer,
    Sector,
    Share,
    Shift,
    WorkCooldown,
)
from ..core.policy_engine import evaluate
from ..core.policy_store import load_active, log_application
from ..core.rules import MAX_WORK_HOURS_PER_DAY, Rules, effective_requirements
from . import catalog
from .countries import CountryInfo, unlocked_sectors
from .government import has_license
from .settlement import require_allowed, settle

__all__ = (
    "CompanyInfo",
    "JobView",
    "assert_can_manage",
    "close_periods",
    "coop_add_member",
    "create_company",
    "deposit",
    "get_company",
    "list_companies",
    "list_employment",
    "list_jobs",
    "list_work_cooldowns",
    "managed_companies",
    "pay_dividends",
    "post_job",
    "process_wages",
    "quit_job",
    "register_shift",
    "take_job",
    "transfer_shares",
    "withdraw",
    "work_cooldown",
)

TOTAL_PRIVATE_SHARES = 1000


class CompanyInfo(msgspec.Struct, frozen=True):
    id: int
    name: str
    sector: str
    company_type: CompanyType
    owner_citizen_id: int | None
    account_id: int
    controllers: frozenset[int]
    holders: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "company_type", CompanyType(self.company_type))


class ShiftRegistration(msgspec.Struct, frozen=True):
    lines: list[str]
    last_worked_at: datetime | None = None
    cooldown: timedelta | None = None


class JobView(msgspec.Struct, frozen=True):
    """A job of a citizen and its progress in a cycle, with the current labor rules applied."""

    id: int
    company: str
    wage: int
    done: int
    required: int
    hours: int


async def get_company(
    session: AsyncSession, info: CountryInfo, company_id: int
) -> CompanyInfo:
    row = (
        await session.execute(
            select(
                Company.id,
                Company.name,
                Sector.key,
                Company.company_type,
                Company.owner_citizen_id,
            )
            .join(Sector, Sector.id == Company.sector_id)
            .where(
                Company.id == company_id,
                Company.country_id == info.id,
                Company.active.is_(True),
            )
        )
    ).first()
    if row is None:
        raise NotFound(
            tr("Company #{id} does not exist in this country.", id=company_id)
        )
    acc = await Ledger.find_account(
        session, AccountKind.COMPANY, row[0], info.currency_id
    )
    assert acc is not None
    shares = {
        c: q
        for c, q in (
            await session.execute(
                select(Share.citizen_id, Share.quantity).where(
                    Share.company_id == row[0], Share.quantity > 0
                )
            )
        ).all()
    }
    total = sum(shares.values())
    if CompanyType(row[3]) is CompanyType.PUBLIC:
        controllers: set[int] = set()
    elif CompanyType(row[3]) is CompanyType.COOPERATIVE:
        controllers = set(shares) | (
            {row[4]} if row[4] else set()
        )  # Each partner may manage the company.
    elif shares:
        controllers = {
            c for c, q in shares.items() if q * 2 > total
        }  # Control requires a majority of shares.
    else:
        controllers = {row[4]} if row[4] else set()
    return CompanyInfo(
        row[0],
        row[1],
        row[2],
        CompanyType(row[3]),
        row[4],
        acc,
        frozenset(controllers),
        len(shares),
    )


def assert_can_manage(
    info: CountryInfo, company: CompanyInfo, citizen_id: int | None, user_id: int
) -> None:
    if company.company_type is CompanyType.PUBLIC:
        if info.representative_id != user_id:
            raise PermissionDenied(
                tr("Public companies are managed by the country's representative.")
            )
    elif citizen_id not in company.controllers:
        raise PermissionDenied(
            tr(
                "Only a company controller (owner, majority shareholder, or partner) can do this."
            )
        )


async def list_companies(
    session: AsyncSession, info: CountryInfo, citizen_id: int | None = None
) -> list[tuple[int, str, str, str, int]]:
    stmt = (
        select(Company.id, Company.name, Sector.key, Company.company_type)
        .join(Sector, Sector.id == Company.sector_id)
        .where(Company.country_id == info.id, Company.active.is_(True))
        .order_by(Company.id)
        .limit(25)
    )
    if citizen_id is not None:
        stmt = stmt.where(
            Company.id.in_(
                select(Share.company_id).where(
                    Share.citizen_id == citizen_id, Share.quantity > 0
                )
            )
        )
    out = []
    for cid, name, sector, ctype in (await session.execute(stmt)).all():
        acc = await Ledger.find_account(
            session, AccountKind.COMPANY, cid, info.currency_id
        )
        out.append(
            (cid, name, sector, ctype, await Ledger.balance(session, acc) if acc else 0)
        )
    return out


async def managed_companies(
    session: AsyncSession, info: CountryInfo, citizen_id: int | None, user_id: int
) -> list[CompanyInfo]:
    """Return the companies a user can manage, including public ones for the representative."""
    owned = Company.id.in_(
        select(Share.company_id).where(
            Share.citizen_id == citizen_id, Share.quantity > 0
        )
    )
    if info.representative_id == user_id:
        owned |= Company.company_type == CompanyType.PUBLIC.value
    ids = await session.execute(
        select(Company.id)
        .where(Company.country_id == info.id, Company.active.is_(True), owned)
        .order_by(Company.id)
        .limit(24)
    )
    result = []
    for company_id in ids.scalars().all():
        company = await get_company(session, info, company_id)
        try:
            assert_can_manage(info, company, citizen_id, user_id)
        except PermissionDenied:
            continue
        result.append(company)
    return result


async def create_company(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    *,
    citizen_id: int | None,
    citizen_account: int | None,
    name: str,
    sector: str,
    company_type: CompanyType | str,
    key: str,
) -> int:
    try:
        company_type = CompanyType(company_type)
    except ValueError:
        raise InvalidInput(
            tr(
                "Invalid company type. Choose one of: {types}.",
                types=", ".join(COMPANY_TYPES),
            )
        ) from None
    sector_data = await catalog.get_sector(session, sector)
    if not 3 <= len(name) <= 40:
        raise InvalidInput(
            tr("Company names must be between 3 and 40 characters long.")
        )
    if sector not in await unlocked_sectors(session, info.id):
        raise PermissionDenied(
            tr("That sector has not been unlocked for this country.")
        )
    if company_type is not CompanyType.PUBLIC:
        if citizen_id is None or citizen_account is None:
            raise InvalidInput(tr("A registered citizen must own the company."))
        owned = (
            await session.execute(
                select(func.count())
                .select_from(Share)
                .join(Company, Company.id == Share.company_id)
                .where(
                    Share.citizen_id == citizen_id,
                    Company.owner_citizen_id == citizen_id,
                    Company.active.is_(True),
                )
            )
        ).scalar_one()
        if owned >= rules["business.max_companies_per_citizen"]:
            raise InvalidInput(
                tr(
                    "Current decree: each citizen may found at most {limit} companies.",
                    limit=rules["business.max_companies_per_citizen"],
                )
            )
    cycle = info.cycle_now()
    ev = evaluate(
        await load_active(session, info.id, PolicyScope.ACTIVITY),
        PolicyScope.ACTIVITY,
        {
            "activity": "company_createstestion",
            "company.sector": sector,
            "company.type": company_type,
            "company.has_license": False,
            "recipe.key": "",
            "runs": 0,
        },
        cycle=cycle,
    )
    require_allowed(ev)
    company = Company(
        country_id=info.id,
        name=name,
        sector_id=sector_data.id,
        company_type=company_type.value,
        owner_citizen_id=None if company_type is CompanyType.PUBLIC else citizen_id,
    )
    try:
        async with session.begin_nested():
            session.add(company)
            await session.flush()
    except IntegrityError:
        raise InvalidInput(tr("A company with that name already exists.")) from None
    await Ledger.ensure_account(
        session,
        country_id=info.id,
        currency_id=info.currency_id,
        owner_kind=AccountKind.COMPANY,
        owner_id=company.id,
    )
    fee = rules["business.createstestion_fee"]
    if (
        fee > 0
        and company_type is not CompanyType.PUBLIC
        and citizen_account is not None
    ):
        await Ledger.post(
            session,
            LedgerEntryKind.FEE,
            [
                Leg(
                    fee,
                    LedgerEntryKind.FEE,
                    citizen_account,
                    info.treasury_id,
                    "company",
                    company.id,
                    "company creation fee",
                )
            ],
            key=f"{key}:fee",
        )
    if company_type is not CompanyType.PUBLIC and citizen_id is not None:
        session.add(
            Share(
                company_id=company.id,
                citizen_id=citizen_id,
                quantity=TOTAL_PRIVATE_SHARES
                if company_type is CompanyType.PRIVATE
                else 1,
            )
        )
        await session.flush()
    return company.id


async def deposit(
    session: AsyncSession,
    company: CompanyInfo,
    from_account: int,
    amount: int,
    key: str,
    actor: int,
) -> None:
    await Ledger.post(
        session,
        LedgerEntryKind.DEPOSIT,
        [
            Leg(
                amount,
                LedgerEntryKind.DEPOSIT,
                from_account,
                company.account_id,
                "company",
                company.id,
            )
        ],
        key=key,
        actor_id=actor,
    )


async def withdraw(
    session: AsyncSession,
    company: CompanyInfo,
    to_account: int,
    amount: int,
    key: str,
    actor: int,
) -> None:
    """Withdrawal by a controller. Companies with multiple shareholders must distribute dividends instead."""
    if company.holders > 1 and company.company_type is not CompanyType.PUBLIC:
        raise InvalidInput(
            tr(
                "This company has multiple shareholders. Use `company dividend` to distribute funds according to their shares."
            )
        )
    await Ledger.post(
        session,
        LedgerEntryKind.WITHDRAWAL,
        [
            Leg(
                amount,
                LedgerEntryKind.WITHDRAWAL,
                company.account_id,
                to_account,
                "company",
                company.id,
            )
        ],
        key=key,
        actor_id=actor,
    )


async def pay_dividends(
    session: AsyncSession,
    info: CountryInfo,
    company: CompanyInfo,
    amount: int,
    key: str,
    actor: int,
) -> int:
    """Distribute ``amount`` among active shareholders in proportion to their shares (rounding remainder stays in the company account)."""
    rows = (
        await session.execute(
            select(Share.citizen_id, Share.quantity)
            .join(Citizen, Citizen.id == Share.citizen_id)
            .where(
                Share.company_id == company.id,
                Share.quantity > 0,
                Citizen.active.is_(True),
            )
        )
    ).all()
    total = sum(q for _, q in rows)
    if total == 0:
        raise InvalidInput(tr("This company has no active shareholders."))
    legs = []
    for cid, qty in rows:
        part = (
            amount * qty // total
            if company.company_type is CompanyType.PRIVATE
            else amount // len(rows)
        )
        acc = await Ledger.find_account(
            session, AccountKind.CITIZEN, cid, info.currency_id
        )
        if part > 0 and acc is not None:
            legs.append(
                Leg(
                    part,
                    LedgerEntryKind.DIVIDEND,
                    company.account_id,
                    acc,
                    "company",
                    company.id,
                    "dividend",
                )
            )
    if not legs:
        raise InvalidInput(tr("The amount is too small to distribute."))
    await Ledger.post(session, LedgerEntryKind.DIVIDEND, legs, key=key, actor_id=actor)
    return len(legs)


async def transfer_shares(
    session: AsyncSession,
    info: CountryInfo,
    company: CompanyInfo,
    *,
    from_citizen: int,
    to_citizen: int,
    quantity: int,
    price: int,
    key: str,
    actor: int,
) -> None:
    """Transfer shares in a private company, with atomic payment when a price is set."""
    if company.company_type is not CompanyType.PRIVATE:
        raise InvalidInput(tr("Shares can only be transferred in private companies."))
    if quantity <= 0 or from_citizen == to_citizen:
        raise InvalidInput(tr("Invalid quantity or recipient."))
    active = (
        await session.execute(
            select(Citizen.id).where(Citizen.id == to_citizen, Citizen.active.is_(True))
        )
    ).first()
    if active is None:
        raise NotFound(tr("The recipient is not an active citizen."))
    if price > 0:
        src = await Ledger.find_account(
            session, AccountKind.CITIZEN, to_citizen, info.currency_id
        )
        dst = await Ledger.find_account(
            session, AccountKind.CITIZEN, from_citizen, info.currency_id
        )
        assert src is not None and dst is not None
        res = await Ledger.post(
            session,
            LedgerEntryKind.TRANSFER,
            [
                Leg(
                    price,
                    LedgerEntryKind.TRANSFER,
                    src,
                    dst,
                    "company",
                    company.id,
                    "shares",
                )
            ],
            key=key,
            actor_id=actor,
        )
        if not res.created:
            return
    taken = await session.execute(
        update(Share)
        .where(
            Share.company_id == company.id,
            Share.citizen_id == from_citizen,
            Share.quantity >= quantity,
        )
        .values(quantity=Share.quantity - quantity)
        .execution_options(synchronize_session=False)
    )
    if taken.rowcount != 1:  # ty: ignore[missing-attribute]
        raise InvalidInput(tr("You do not own that many shares."))
    given = await session.execute(
        update(Share)
        .where(Share.company_id == company.id, Share.citizen_id == to_citizen)
        .values(quantity=Share.quantity + quantity)
        .execution_options(synchronize_session=False)
    )
    if given.rowcount == 0:  # ty: ignore[missing-attribute]
        await insert_unique(
            session,
            Share(company_id=company.id, citizen_id=to_citizen, quantity=quantity),
            tr("A concurrent operation changed these shares."),
        )


async def coop_add_member(
    session: AsyncSession, company: CompanyInfo, citizen_id: int
) -> None:
    if company.company_type is not CompanyType.COOPERATIVE:
        raise InvalidInput(tr("Only cooperatives can add shareholders by invitation."))
    exists = (
        await session.execute(
            select(Share.id).where(
                Share.company_id == company.id, Share.citizen_id == citizen_id
            )
        )
    ).first()
    if exists:
        raise InvalidInput(tr("This citizen is already a partner."))
    await insert_unique(
        session,
        Share(company_id=company.id, citizen_id=citizen_id, quantity=1),
        tr("This citizen is already a partner."),
    )


# ------------------------------------------------------------------ employment and labor rules


async def post_job(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    company: CompanyInfo,
    *,
    title: str,
    wage: int,
    shifts: int,
    hours: int,
    slots: int,
) -> int:
    if not 3 <= len(title) <= 48 or not 1 <= slots <= 50:
        raise InvalidInput(
            tr("Job titles must be 3 to 48 characters long, with 1 to 50 openings.")
        )
    if not 1 <= hours <= rules["labor.max_hours_per_shift"]:
        raise PermissionDenied(
            tr(
                "Current decree: shifts can be at most {limit} hours long.",
                limit=rules["labor.max_hours_per_shift"],
            )
        )
    if not 1 <= shifts <= rules["labor.max_shifts_per_cycle"]:
        raise PermissionDenied(
            tr(
                "Current decree: maximum {limit} shifts per cycle.",
                limit=rules["labor.max_shifts_per_cycle"],
            )
        )
    max_hours = min(rules["labor.max_hours_per_cycle"], MAX_WORK_HOURS_PER_DAY)
    if shifts * hours > max_hours:
        raise PermissionDenied(
            tr(
                "This job asks for {hours} work hours per day. The limit is {limit}, leaving at least 5 hours free.",
                hours=shifts * hours,
                limit=max_hours,
            )
        )
    minimum = rules["labor.min_wage_per_hour"] * shifts * hours
    if wage < minimum:
        raise PermissionDenied(
            tr(
                "Current minimum wage is {wage}/h → at least {minimum} for this position.",
                wage=info.fmt(rules["labor.min_wage_per_hour"]),
                minimum=info.fmt(minimum),
            )
        )
    ev = evaluate(
        await load_active(session, info.id, PolicyScope.LABOR),
        PolicyScope.LABOR,
        {
            "wage": wage,
            "hours_per_cycle": shifts * hours,
            "shifts_per_cycle": shifts,
            "hourly_wage": wage // (shifts * hours),
            "company.sector": company.sector,
            "company.type": company.company_type,
        },
        cycle=info.cycle_now(),
    )
    require_allowed(ev)
    job = JobOffer(
        company_id=company.id,
        title=title,
        wage=wage,
        shifts_per_cycle=shifts,
        hours_per_shift=hours,
        slots=slots,
    )
    session.add(job)
    await session.flush()
    return job.id


async def list_jobs(
    session: AsyncSession, info: CountryInfo
) -> list[tuple[int, str, str, int, int, int, int]]:
    rows = await session.execute(
        select(
            JobOffer.id,
            JobOffer.title,
            Company.name,
            JobOffer.wage,
            JobOffer.shifts_per_cycle,
            JobOffer.hours_per_shift,
            JobOffer.slots,
        )
        .join(Company, Company.id == JobOffer.company_id)
        .where(
            Company.country_id == info.id, Company.active.is_(True), JobOffer.slots > 0
        )
        .order_by(JobOffer.id)
        .limit(20)
    )
    return [tuple(r) for r in rows]


async def take_job(
    session: AsyncSession, info: CountryInfo, rules: Rules, citizen_id: int, job_id: int
) -> str:
    job = (
        await session.execute(
            select(
                JobOffer.company_id,
                JobOffer.wage,
                JobOffer.shifts_per_cycle,
                JobOffer.hours_per_shift,
                JobOffer.title,
            )
            .join(Company, Company.id == JobOffer.company_id)
            .where(JobOffer.id == job_id, Company.country_id == info.id)
        )
    ).first()
    if job is None:
        raise NotFound(tr("Job offer not found."))
    company_id, wage, shifts, hours, title = job
    if (
        await session.execute(
            select(Share.id).where(
                Share.company_id == company_id,
                Share.citizen_id == citizen_id,
                Share.quantity > 0,
            )
        )
    ).first():
        raise InvalidInput(
            tr("You cannot work for a company in which you are a shareholder.")
        )
    mine = (
        await session.execute(
            select(func.count())
            .select_from(Employment)
            .where(Employment.citizen_id == citizen_id, Employment.active.is_(True))
        )
    ).scalar_one()
    if mine >= rules["labor.max_jobs_per_citizen"]:
        raise PermissionDenied(
            tr(
                "Current decree: the maximum is {limit} concurrent jobs.",
                limit=rules["labor.max_jobs_per_citizen"],
            )
        )
    staff = (
        await session.execute(
            select(func.count())
            .select_from(Employment)
            .where(Employment.company_id == company_id, Employment.active.is_(True))
        )
    ).scalar_one()
    if staff >= rules["labor.max_workers_per_company"]:
        raise PermissionDenied(
            tr(
                "The company has reached the maximum number of workers allowed by decree."
            )
        )
    scheduled_shifts = scheduled_hours = 0
    active_jobs = (
        await session.execute(
            select(
                Employment.shifts_required, Employment.hours_per_shift, Employment.wage
            ).where(Employment.citizen_id == citizen_id, Employment.active.is_(True))
        )
    ).all()
    for active_shifts, active_hours, active_wage in active_jobs:
        required, _ = effective_requirements(
            active_shifts, active_hours, active_wage, rules
        )
        scheduled_shifts += required
        scheduled_hours += required * active_hours

    required, _ = effective_requirements(shifts, hours, wage, rules)
    max_shifts = rules["labor.max_shifts_per_cycle"]
    max_hours = min(rules["labor.max_hours_per_cycle"], MAX_WORK_HOURS_PER_DAY)
    if scheduled_shifts + required > max_shifts:
        raise PermissionDenied(
            tr(
                "You would need {shifts} shifts per day across your jobs, but the limit is {limit}.",
                shifts=scheduled_shifts + required,
                limit=max_shifts,
            )
        )
    if scheduled_hours + required * hours > max_hours:
        raise PermissionDenied(
            tr(
                "You would need {hours} work hours per day across your jobs, but the limit is {limit} (with 5 hours kept free).",
                hours=scheduled_hours + required * hours,
                limit=max_hours,
            )
        )

    res = await session.execute(
        update(JobOffer)
        .where(JobOffer.id == job_id, JobOffer.slots > 0)
        .values(slots=JobOffer.slots - 1)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise InvalidInput(tr("This offer has no openings remaining."))
    prev = (
        await session.execute(
            select(Employment).where(
                Employment.company_id == company_id, Employment.citizen_id == citizen_id
            )
        )
    ).scalar_one_or_none()
    cycle = info.cycle_now()
    if prev is not None:
        if prev.active:
            raise InvalidInput(tr("You already work for this company."))
        (
            prev.active,
            prev.wage,
            prev.shifts_required,
            prev.hours_per_shift,
            prev.started_cycle,
        ) = True, wage, shifts, hours, cycle
    else:
        await insert_unique(
            session,
            Employment(
                company_id=company_id,
                citizen_id=citizen_id,
                wage=wage,
                shifts_required=shifts,
                hours_per_shift=hours,
                started_cycle=cycle,
            ),
            tr("You already work for this company."),
        )
    return title


async def list_employment(
    session: AsyncSession, rules: Rules, citizen_id: int, cycle: int
) -> list[JobView]:
    """Return the active jobs of a citizen with the shifts recorded in ``cycle``."""
    done = (
        select(func.count())
        .select_from(Shift)
        .where(Shift.employment_id == Employment.id, Shift.cycle == cycle)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(
            Employment.id,
            Company.name,
            Employment.wage,
            Employment.shifts_required,
            Employment.hours_per_shift,
            done,
        )
        .join(Company, Company.id == Employment.company_id)
        .where(Employment.citizen_id == citizen_id, Employment.active.is_(True))
        .order_by(Employment.id)
    )
    jobs = []
    for job_id, company, wage, shifts, hours, recorded in rows:
        required, pay = effective_requirements(shifts, hours, wage, rules)
        jobs.append(JobView(job_id, company, pay, recorded, required, hours))
    return jobs


async def quit_job(session: AsyncSession, citizen_id: int, employment_id: int) -> None:
    res = await session.execute(
        update(Employment)
        .where(Employment.id == employment_id, Employment.citizen_id == citizen_id)
        .values(active=False)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise NotFound(tr("You do not have that job."))


async def work_cooldown(
    session: AsyncSession, country_id: int, citizen_id: int
) -> tuple[datetime, timedelta] | None:
    row = (
        await session.execute(
            select(WorkCooldown.last_worked_at, WorkCooldown.cooldown_seconds).where(
                WorkCooldown.country_id == country_id,
                WorkCooldown.citizen_id == citizen_id,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    last_worked_at, seconds = row
    last_worked_at = (
        last_worked_at.replace(tzinfo=UTC)
        if last_worked_at.tzinfo is None
        else last_worked_at.astimezone(UTC)
    )
    return last_worked_at, timedelta(seconds=seconds)


async def list_work_cooldowns(
    session: AsyncSession,
) -> dict[tuple[int, int], tuple[datetime, timedelta]]:
    rows = (
        await session.execute(
            select(
                Country.guild_id,
                Citizen.discord_id,
                WorkCooldown.last_worked_at,
                WorkCooldown.cooldown_seconds,
            )
            .join(Citizen, Citizen.id == WorkCooldown.citizen_id)
            .join(Country, Country.id == WorkCooldown.country_id)
        )
    ).all()
    return {
        (guild_id, discord_id): (
            last.replace(tzinfo=UTC) if last.tzinfo is None else last.astimezone(UTC),
            timedelta(seconds=seconds),
        )
        for guild_id, discord_id, last, seconds in rows
    }


async def register_shift(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    citizen_id: int,
    cycle: int,
    last_work: tuple[datetime, timedelta] | None,
) -> ShiftRegistration:
    """Record a shift for one job, respecting decree limits on shifts and hours per cycle across all companies."""
    jobs = (
        await session.execute(
            select(
                Employment.id,
                Company.name,
                Employment.shifts_required,
                Employment.hours_per_shift,
                Employment.wage,
            )
            .join(Company, Company.id == Employment.company_id)
            .where(Employment.citizen_id == citizen_id, Employment.active.is_(True))
            .order_by(Employment.id)
        )
    ).all()
    emp_ids = [j[0] for j in jobs]
    if not emp_ids:
        return ShiftRegistration([])
    now = datetime.now(UTC)
    if last_work is not None:
        last_at, duration = last_work
        if last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=UTC)
        remaining = (last_at + duration - now).total_seconds()
        if remaining > 0:
            minutes = max(1, ceil(remaining / 60))
            raise PermissionDenied(
                tr(
                    "Your last shift is still in progress. Try again in about {minutes} minute(s).",
                    minutes=minutes,
                )
            )
    shifts_total, hours_total = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(Shift.hours), 0)).where(
                Shift.employment_id.in_(emp_ids), Shift.cycle == cycle
            )
        )
    ).one()
    out = []
    recorded_hours: list[int] = []
    max_shifts = rules["labor.max_shifts_per_cycle"]
    max_hours = min(rules["labor.max_hours_per_cycle"], MAX_WORK_HOURS_PER_DAY)
    for emp_id, name, required, hps, wage in jobs:
        need, _ = effective_requirements(required, hps, wage, rules)
        done = (
            await session.execute(
                select(func.count())
                .select_from(Shift)
                .where(Shift.employment_id == emp_id, Shift.cycle == cycle)
            )
        ).scalar_one()
        note = ""
        if done < need:
            if shifts_total + 1 > max_shifts:
                note = tr(
                    "legal limit of {limit} shifts per cycle reached", limit=max_shifts
                )
            elif hours_total + hps > max_hours:
                note = tr(
                    "legal limit of {limit} hours per cycle reached", limit=max_hours
                )
            else:
                try:
                    async with session.begin_nested():
                        session.add(
                            Shift(
                                employment_id=emp_id,
                                cycle=cycle,
                                seq=done,
                                hours=hps,
                                created_at=now,
                            )
                        )
                        await session.flush()
                    done += 1
                    shifts_total += 1
                    hours_total += hps
                    recorded_hours.append(hps)
                except IntegrityError:
                    pass
        out.append(
            tr(
                "🛠️ **{company}**: {done} of {required} shifts, {hours} h each{note}",
                company=name,
                done=done,
                required=need,
                hours=hps,
                note=" — " + note if note else "",
            )
        )
    out.append(
        tr(
            "Today: {shifts} of {max_shifts} shifts and {hours} of {max_hours} hours allowed",
            shifts=shifts_total,
            max_shifts=max_shifts,
            hours=hours_total,
            max_hours=max_hours,
        )
    )
    if not recorded_hours:
        return ShiftRegistration(out)

    cooldown = timedelta(
        seconds=ceil(max(recorded_hours) * info.cycle_seconds / 86_400)
    )
    stored = (
        await session.execute(
            select(WorkCooldown).where(
                WorkCooldown.country_id == info.id,
                WorkCooldown.citizen_id == citizen_id,
            )
        )
    ).scalar_one_or_none()
    if stored is None:
        session.add(
            WorkCooldown(
                country_id=info.id,
                citizen_id=citizen_id,
                last_worked_at=now,
                cooldown_seconds=ceil(cooldown.total_seconds()),
            )
        )
    else:
        stored.last_worked_at = now
        stored.cooldown_seconds = ceil(cooldown.total_seconds())
    await session.flush()
    return ShiftRegistration(out, now, cooldown)


async def process_wages(
    session: AsyncSession, info: CountryInfo, rules: Rules, cycle: int
) -> int:
    """Pay wages for the closed cycle, applying current rules (required shifts and minimum wage)."""
    policies = await load_active(session, info.id, PolicyScope.LABOR)
    rows = (
        await session.execute(
            select(
                Employment.id,
                Employment.company_id,
                Employment.citizen_id,
                Employment.wage,
                Employment.shifts_required,
                Employment.hours_per_shift,
                Sector.key,
                Company.company_type,
            )
            .join(Company, Company.id == Employment.company_id)
            .join(Sector, Sector.id == Company.sector_id)
            .where(
                Company.country_id == info.id,
                Employment.active.is_(True),
                Employment.started_cycle <= cycle,
            )
        )
    ).all()
    paid = 0
    for emp_id, company_id, citizen_id, wage, required, hps, sector, ctype in rows:
        need, eff_wage = effective_requirements(required, hps, wage, rules)
        done = (
            await session.execute(
                select(func.count())
                .select_from(Shift)
                .where(Shift.employment_id == emp_id, Shift.cycle == cycle)
            )
        ).scalar_one()
        if done < need:
            continue
        payer = await Ledger.find_account(
            session, AccountKind.COMPANY, company_id, info.currency_id
        )
        payee = await Ledger.find_account(
            session, AccountKind.CITIZEN, citizen_id, info.currency_id
        )
        hours = need * hps
        ev = evaluate(
            policies,
            PolicyScope.LABOR,
            {
                "wage": eff_wage,
                "hours_per_cycle": hours,
                "shifts_per_cycle": need,
                "hourly_wage": eff_wage // max(hours, 1),
                "company.sector": sector,
                "company.type": ctype,
            },
            cycle=cycle,
        )
        try:
            async with session.begin_nested():
                if payer is None or payee is None:
                    raise EconomyError("account not found")
                res = await settle(
                    session,
                    kind=LedgerEntryKind.WAGE,
                    scope=PolicyScope.LABOR,
                    payer=payer,
                    payee=payee,
                    treasury=info.treasury_id,
                    amount=eff_wage,
                    ev=ev,
                    subsidy_to=payer,
                    key=f"wage:{emp_id}:{cycle}",
                    ref_type="employment",
                    ref_id=emp_id,
                    memo="wage",
                )
                paid += 1 if res.created else 0
        except EconomyError:
            await session.execute(
                update(Employment)
                .where(Employment.id == emp_id)
                .values(missed_payments=Employment.missed_payments + 1)
            )
    return paid


async def close_periods(session: AsyncSession, info: CountryInfo, cycle: int) -> int:
    """Close the accounting period (revenue − wages − cost of goods sold) and apply ``company_period`` policies."""
    start, end = info.cycle_bounds(cycle)
    policies = await load_active(session, info.id, PolicyScope.COMPANY_PERIOD)
    companies = (
        await session.execute(
            select(Company.id, Sector.key, Company.company_type)
            .join(Sector, Sector.id == Company.sector_id)
            .where(Company.country_id == info.id, Company.active.is_(True))
        )
    ).all()
    closed = 0
    for company_id, sector, ctype in companies:
        if (
            await session.execute(
                select(CompanyPeriod.id).where(
                    CompanyPeriod.company_id == company_id, CompanyPeriod.cycle == cycle
                )
            )
        ).first():
            continue
        acc = await Ledger.find_account(
            session, AccountKind.COMPANY, company_id, info.currency_id
        )
        if acc is None:
            continue
        income = await Ledger.sum_entries(
            session,
            info.currency_id,
            [LedgerEntryKind.SALE],
            start,
            end,
            to_account=acc,
        )
        wages = await Ledger.sum_entries(
            session,
            info.currency_id,
            [LedgerEntryKind.WAGE],
            start,
            end,
            from_account=acc,
        )
        cogs = (
            await session.execute(
                select(bigsum(CogsEntry.amount)).where(
                    CogsEntry.company_id == company_id, CogsEntry.cycle == cycle
                )
            )
        ).scalar_one()
        costs, workers = (
            wages + cogs,
            (
                await session.execute(
                    select(func.count())
                    .select_from(Employment)
                    .where(
                        Employment.company_id == company_id, Employment.active.is_(True)
                    )
                )
            ).scalar_one(),
        )
        profit = income - costs
        await insert_unique(
            session,
            CompanyPeriod(
                company_id=company_id,
                cycle=cycle,
                gross_income=income,
                costs=costs,
                profit=profit,
            ),
            tr("This accounting period is already closed."),
        )
        ev = evaluate(
            policies,
            PolicyScope.COMPANY_PERIOD,
            {
                "gross_income": income,
                "costs": costs,
                "profit": profit,
                "workers": workers,
                "company.sector": sector,
                "company.type": ctype,
                "company.has_license": await has_license(
                    session, company_id, sector, cycle
                ),
            },
            cycle=cycle,
        )
        if not ev.charges:
            continue
        try:
            async with session.begin_nested():
                legs = [
                    Leg(
                        c.amount,
                        LedgerEntryKind(c.kind),
                        acc,
                        info.treasury_id,
                        "policy",
                        c.policy_id,
                        c.label,
                    )
                    for c in ev.charges
                    if c.kind != "subsidy"
                ]
                available = await Ledger.balance(session, info.treasury_id)
                for c in ev.charges:
                    if c.kind == "subsidy" and available > 0:
                        paid = min(c.amount, available)
                        available -= paid
                        legs.append(
                            Leg(
                                paid,
                                LedgerEntryKind.SUBSIDY,
                                info.treasury_id,
                                acc,
                                "policy",
                                c.policy_id,
                                c.label,
                            )
                        )
                if legs:
                    res = await Ledger.post(
                        session,
                        LedgerEntryKind.PERIOD_CLOSE,
                        legs,
                        key=f"period:{company_id}:{cycle}",
                    )
                    await log_application(
                        session, res.operation_id, "company_period", ev
                    )
                    closed += 1
        except EconomyError:
            pass  # If the company lacks liquidity, leave the tax unpaid; do not create money.
    return closed
