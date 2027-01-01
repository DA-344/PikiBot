"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.dbutil import insert_unique
from ..core.enums import CompanyType, LedgerEntryKind, ProjectStatus
from ..core.errors import InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import (
    Citizen,
    Company,
    Country,
    Employment,
    LedgerEntry,
    License,
    MilestoneClaim,
    MilestoneType,
    Project,
    ProjectType,
    Sector,
    SectorUnlock,
)
from . import catalog
from .countries import CountryInfo, burn, unlocked_sectors

if TYPE_CHECKING:
    from .companies import CompanyInfo

__all__ = (
    "assert_government",
    "check_milestones",
    "complete_projects",
    "development_points",
    "fund_company",
    "grant_license",
    "has_license",
    "production_bonus",
    "project_effect",
    "set_representative",
    "start_project",
    "unlock_sector",
)


def assert_government(info: CountryInfo, user_id: int) -> None:
    """Government authority: only the representative has policy authority, separate from Discord permissions."""
    if info.representative_id != user_id:
        raise PermissionDenied(tr("Only the country's representative can do this."))


async def set_representative(
    session: AsyncSession, info: CountryInfo, discord_id: int | None
) -> None:
    citizen_id = None
    if discord_id is not None:
        citizen_id = (
            await session.execute(
                select(Citizen.id).where(
                    Citizen.country_id == info.id,
                    Citizen.discord_id == discord_id,
                    Citizen.active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if citizen_id is None:
            raise InvalidInput(
                tr("The representative must be a registered, active citizen.")
            )
    await session.execute(
        update(Country)
        .where(Country.id == info.id)
        .values(representative_citizen_id=citizen_id)
    )


async def fund_company(
    session: AsyncSession,
    info: CountryInfo,
    company: CompanyInfo,
    amount: int,
    key: str,
    actor: int,
) -> None:
    """Move money from the treasury to a public company."""
    assert_government(info, actor)
    if company.company_type is not CompanyType.PUBLIC:
        raise InvalidInput(tr("Only public companies can receive government funding."))
    kind = LedgerEntryKind.TRANSFER
    await Ledger.post(
        session,
        kind,
        [
            Leg(
                amount,
                kind,
                info.treasury_id,
                company.account_id,
                "company",
                company.id,
                "public funding",
            )
        ],
        key=key,
        actor_id=actor,
    )


async def development_points(session: AsyncSession, country_id: int) -> int:
    return (
        await session.execute(
            select(Country.development_points).where(Country.id == country_id)
        )
    ).scalar_one()


async def _spend_points(session: AsyncSession, country_id: int, points: int) -> None:
    res = await session.execute(
        update(Country)
        .where(Country.id == country_id, Country.development_points >= points)
        .values(development_points=Country.development_points - points)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:  # ty: ignore[missing-attribute]
        raise InvalidInput(tr("Not enough development points."))


async def unlock_sector(session: AsyncSession, info: CountryInfo, sector: str) -> int:
    spec = await catalog.get_sector(session, sector)
    have = await unlocked_sectors(session, info.id)
    if sector in have:
        raise InvalidInput(tr("The sector is already unlocked."))
    missing = [r for r in spec.requires if r not in have]
    if missing:
        raise InvalidInput(
            tr("Unlock these sectors first: {sectors}.", sectors=", ".join(missing))
        )
    await _spend_points(session, info.id, spec.cost_points)
    await insert_unique(
        session,
        SectorUnlock(country_id=info.id, sector_id=spec.id),
        tr("The sector is already unlocked."),
    )
    return spec.cost_points


async def grant_license(
    session: AsyncSession,
    info: CountryInfo,
    company_id: int,
    sector: str,
    granted_by: int,
    expires_cycle: int | None,
) -> None:
    """Authorize a company to operate in a sector (separate from unlocking the sector for the country)."""
    row = (
        await session.execute(
            select(Company.id).where(
                Company.id == company_id, Company.country_id == info.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(tr("Company not found in this country."))
    spec = await catalog.get_sector(session, sector)
    if sector not in await unlocked_sectors(session, info.id):
        raise InvalidInput(tr("The sector is not unlocked for the country yet."))
    existing = (
        await session.execute(
            select(License).where(
                License.company_id == company_id, License.sector_id == spec.id
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.expires_cycle, existing.granted_by = expires_cycle, granted_by
    else:
        await insert_unique(
            session,
            License(
                country_id=info.id,
                company_id=company_id,
                sector_id=spec.id,
                granted_by=granted_by,
                expires_cycle=expires_cycle,
            ),
            tr("The company already has that licence."),
        )
    await session.flush()


async def has_license(
    session: AsyncSession, company_id: int, sector: str, cycle: int
) -> bool:
    lic = (
        await session.execute(
            select(License.expires_cycle)
            .join(Sector, Sector.id == License.sector_id)
            .where(License.company_id == company_id, Sector.key == sector)
        )
    ).first()
    return lic is not None and (lic[0] is None or lic[0] >= cycle)


async def start_project(
    session: AsyncSession, info: CountryInfo, key: str, cycle: int, actor_id: int
) -> int:
    spec = await catalog.get_project(session, key)
    if (
        await session.execute(
            select(Project.id).where(
                Project.country_id == info.id, Project.project_type_id == spec.id
            )
        )
    ).first():
        raise InvalidInput(tr("That project has already been started."))
    cost = spec.cost_major * 10**info.decimals
    await _spend_points(session, info.id, spec.cost_points)
    # Explicitly remove this expense from circulation for an auditable record (a documented design decision).
    await burn(
        session,
        info.treasury_id,
        cost,
        actor_id=actor_id,
        reason=f"project {key}",
        key=f"project:{info.id}:{key}",
    )
    await insert_unique(
        session,
        Project(
            country_id=info.id,
            project_type_id=spec.id,
            started_cycle=cycle,
            finish_cycle=cycle + spec.duration_cycles,
        ),
        tr("That project has already been started."),
    )
    return spec.duration_cycles


async def complete_projects(
    session: AsyncSession, info: CountryInfo, cycle: int
) -> None:
    await session.execute(
        update(Project)
        .where(
            Project.country_id == info.id,
            Project.status == ProjectStatus.BUILDING,
            Project.finish_cycle <= cycle,
        )
        .values(status=ProjectStatus.DONE.value)
    )


async def project_effect(session: AsyncSession, country_id: int, effect: str) -> int:
    """Combine effects (``production_bonus``, ``freight_discount``, or ``trade_enabled``) from completed country projects."""
    column = {
        "production_bonus": ProjectType.production_bonus,
        "freight_discount": ProjectType.freight_discount,
        "trade_enabled": ProjectType.trade_enabled,
    }[effect]
    rows = (
        (
            await session.execute(
                select(column)
                .join(Project, Project.project_type_id == ProjectType.id)
                .where(
                    Project.country_id == country_id,
                    Project.status == ProjectStatus.DONE,
                )
            )
        )
        .scalars()
        .all()
    )
    return sum(int(v) for v in rows)


async def production_bonus(session: AsyncSession, country_id: int) -> int:
    return await project_effect(session, country_id, "production_bonus")


async def check_milestones(
    session: AsyncSession, info: CountryInfo, cycle: int
) -> list[str]:
    """Award verifiable milestones once per country, enforced by a unique constraint. Thresholds are stored in the database."""
    milestones = await catalog.get_milestones(session)
    claimed = set(
        (
            await session.execute(
                select(MilestoneType.key)
                .join(MilestoneClaim, MilestoneClaim.milestone_id == MilestoneType.id)
                .where(MilestoneClaim.country_id == info.id)
            )
        ).scalars()
    )
    start, end = info.cycle_bounds(cycle)
    awarded: list[str] = []

    async def count(stmt) -> int:
        return (await session.execute(stmt)).scalar_one()

    checks = {
        "first_company": lambda: count(
            select(func.count())
            .select_from(Company)
            .where(Company.country_id == info.id)
        ),
        "five_employed": lambda: count(
            select(func.count(func.distinct(Employment.citizen_id)))
            .join(Company, Company.id == Employment.company_id)
            .where(Company.country_id == info.id, Employment.active.is_(True))
        ),
        "market_activity": lambda: count(
            select(func.count(func.distinct(LedgerEntry.from_account_id))).where(
                LedgerEntry.currency_id == info.currency_id,
                LedgerEntry.kind == LedgerEntryKind.SALE.value,
                LedgerEntry.created_at >= start,
                LedgerEntry.created_at < end,
            )
        ),
        "first_international_trade": lambda: count(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.currency_id == info.currency_id,
                or_(
                    LedgerEntry.kind == LedgerEntryKind.FX_IN.value,
                    LedgerEntry.ref_type == "export",
                ),
            )
        ),
        "first_project_done": lambda: count(
            select(func.count())
            .select_from(Project)
            .where(Project.country_id == info.id, Project.status == ProjectStatus.DONE)
        ),
    }
    for key, getter in checks.items():
        m = milestones.get(key)
        if m is None or key in claimed:
            continue
        if await getter() >= m.threshold:
            try:
                async with session.begin_nested():
                    session.add(
                        MilestoneClaim(
                            country_id=info.id,
                            milestone_id=m.id,
                            points=m.points,
                            cycle=cycle,
                        )
                    )
                    await session.flush()
            except IntegrityError:
                continue
            await session.execute(
                update(Country)
                .where(Country.id == info.id)
                .values(development_points=Country.development_points + m.points)
            )
            awarded.append(key)
    return awarded
