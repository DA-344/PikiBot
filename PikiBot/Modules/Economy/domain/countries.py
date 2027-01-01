"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import msgspec
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.dbutil import insert_unique
from ..core.enums import AccountKind, GovernmentType, LedgerEntryKind
from ..core.errors import InvalidInput, NoEconomy, NotCitizen, PermissionDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg
from ..core.models import Citizen, Country, Currency, Employment, Sector, SectorUnlock
from ..core.money import format_money, to_minor
from ..core.rules import Rules
from ..core.settings import EconomySettings

__all__ = (
    "CountryInfo",
    "burn",
    "deactivate_citizen",
    "found_country",
    "get_citizen",
    "load_country",
    "mint",
    "register_citizen",
    "unlocked_sectors",
)


class CountryInfo(msgspec.Struct, frozen=True):
    """Immutable snapshot of a country in this database (simple values safe to use outside the session)."""

    id: int
    guild_id: int
    name: str
    government_type: GovernmentType
    representative_id: int | None
    term_end_cycle: int | None
    currency_id: int
    code: str
    symbol: str
    decimals: int
    treasury_id: int
    cycle_seconds: int
    cycle_epoch: datetime

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "government_type", GovernmentType(self.government_type)
        )

    def fmt(self, amount: int) -> str:
        return format_money(amount, self.symbol, self.decimals)

    def parse(self, text: str) -> int:
        amount = to_minor(text, self.decimals)
        if amount <= 0:
            raise InvalidInput(tr("The amount must be positive."))
        return amount

    # The economic cycle (“day”) lasts as long as the country chose when it was founded.
    def cycle_at(self, when: datetime | None = None) -> int:
        when = when or datetime.now(UTC)
        return int(
            (when - self.cycle_epoch.replace(tzinfo=UTC)).total_seconds()
            // self.cycle_seconds
        )

    def cycle_now(self) -> int:
        return self.cycle_at()

    def cycle_bounds(self, cycle: int) -> tuple[datetime, datetime]:
        start = self.cycle_epoch.replace(tzinfo=UTC) + timedelta(
            seconds=cycle * self.cycle_seconds
        )
        return start, start + timedelta(seconds=self.cycle_seconds)


async def load_country(
    session: AsyncSession, *, guild_id: int | None = None, country_id: int | None = None
) -> CountryInfo:
    """Load a country by server (``guild_id``) or country ID. Each server corresponds to exactly one country."""
    stmt = (
        select(
            Country.id,
            Country.guild_id,
            Country.name,
            Country.government_type,
            Citizen.discord_id,
            Country.term_end_cycle,
            Currency.id,
            Currency.code,
            Currency.symbol,
            Currency.decimals,
            Country.cycle_seconds,
            Country.cycle_epoch,
        )
        .join(Currency, Currency.country_id == Country.id)
        .outerjoin(
            Citizen, Citizen.id == Country.representative_citizen_id
        )  # The representative is a citizen (foreign key).
    )
    stmt = (
        stmt.where(Country.guild_id == guild_id)
        if guild_id is not None
        else stmt.where(Country.id == country_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise NoEconomy(
            tr(
                "This server has no economy yet. An administrator can set it up with `eco menu` or `gov admin found`."
            )
        )
    treasury = await Ledger.find_account(session, AccountKind.TREASURY, row[0], row[6])
    assert treasury is not None
    return CountryInfo(
        row[0],
        row[1],
        row[2],
        GovernmentType(row[3]),
        *row[4:10],
        treasury,
        row[10],
        row[11],
    )


async def found_country(
    session: AsyncSession,
    settings: EconomySettings,
    *,
    guild_id: int,
    name: str,
    code: str,
    symbol: str,
    decimals: int,
    currency_name: str,
    cycle_hours: int | None,
) -> CountryInfo:
    if not 3 <= len(name) <= 32:
        raise InvalidInput(
            tr("Country names must be between 3 and 32 characters long.")
        )
    if not re.fullmatch(r"[A-Z]{2,5}", code):
        raise InvalidInput(
            tr("The currency code must contain 2 to 5 uppercase letters.")
        )
    if not 1 <= len(symbol) <= 4 or not 0 <= decimals <= 4:
        raise InvalidInput(
            tr("The symbol must be 1 to 4 characters long, with 0 to 4 decimal places.")
        )
    seconds = (
        settings.default_cycle_seconds if cycle_hours is None else cycle_hours * 3600
    )
    if not settings.min_cycle_seconds <= seconds <= settings.max_cycle_seconds:
        raise InvalidInput(
            tr(
                "Cycle length must be between {min} and {max} hours.",
                min=settings.min_cycle_seconds // 3600,
                max=settings.max_cycle_seconds // 3600,
            )
        )
    if (
        await session.execute(select(Country.id).where(Country.guild_id == guild_id))
    ).first():
        raise InvalidInput(tr("This server already has an economy."))
    if (await session.execute(select(Country.id).where(Country.name == name))).first():
        raise InvalidInput(
            tr("A country with that name already exists on the server network.")
        )
    if (
        await session.execute(select(Currency.id).where(Currency.code == code))
    ).first():
        raise InvalidInput(tr("A currency with that code already exists."))
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    country = Country(
        guild_id=guild_id, name=name, cycle_seconds=seconds, cycle_epoch=now
    )
    session.add(country)
    await session.flush()
    currency = Currency(
        country_id=country.id,
        code=code,
        name=currency_name[:32],
        symbol=symbol,
        decimals=decimals,
    )
    session.add(currency)
    await session.flush()
    treasury_id = await Ledger.ensure_account(
        session,
        country_id=country.id,
        currency_id=currency.id,
        owner_kind=AccountKind.TREASURY,
        owner_id=country.id,
    )
    starting_funds = settings.starting_treasury_major * 10**decimals
    if starting_funds > 0:
        await Ledger.post(
            session,
            LedgerEntryKind.MINT,
            [
                Leg(
                    starting_funds,
                    LedgerEntryKind.MINT,
                    None,
                    treasury_id,
                    memo="starting treasury funds",
                )
            ],
            reason="starting treasury funds",
        )
    for sid in (
        (await session.execute(select(Sector.id).where(Sector.starter.is_(True))))
        .scalars()
        .all()
    ):
        session.add(SectorUnlock(country_id=country.id, sector_id=sid))
    await session.flush()
    return await load_country(session, country_id=country.id)


async def register_citizen(
    session: AsyncSession, info: CountryInfo, rules: Rules, discord_id: int
) -> int:
    existing = (
        await session.execute(
            select(Citizen).where(
                Citizen.country_id == info.id, Citizen.discord_id == discord_id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.active:
            raise InvalidInput(tr("You are already registered as a citizen."))
        existing.active = True  # Rejoining the server restores access to the existing account and history.
        return existing.id
    if not rules["citizen.registration_open"]:
        raise PermissionDenied(
            tr("The government has closed registration for new citizens.")
        )
    citizen = Citizen(country_id=info.id, discord_id=discord_id)
    await insert_unique(
        session, citizen, tr("You are already registered as a citizen.")
    )
    await Ledger.ensure_account(
        session,
        country_id=info.id,
        currency_id=info.currency_id,
        owner_kind=AccountKind.CITIZEN,
        owner_id=citizen.id,
    )
    return citizen.id


async def deactivate_citizen(
    session: AsyncSession, country_id: int, discord_id: int
) -> bool:
    """Suspend a citizen's participation when they leave, while preserving their account, goods, and ownership."""
    from sqlalchemy import update

    row = (
        await session.execute(
            select(Citizen).where(
                Citizen.country_id == country_id,
                Citizen.discord_id == discord_id,
                Citizen.active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    row.active = False
    await session.execute(
        update(Employment).where(Employment.citizen_id == row.id).values(active=False)
    )
    return True


async def get_citizen(
    session: AsyncSession, info: CountryInfo, discord_id: int
) -> tuple[int, int]:
    """Return ``(citizen_id, account_id)`` for an active citizen."""
    cid = (
        await session.execute(
            select(Citizen.id).where(
                Citizen.country_id == info.id,
                Citizen.discord_id == discord_id,
                Citizen.active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if cid is None:
        raise NotCitizen(tr("You have not joined this economy yet."))
    acc = await Ledger.find_account(session, AccountKind.CITIZEN, cid, info.currency_id)
    assert acc is not None
    return cid, acc


async def unlocked_sectors(session: AsyncSession, country_id: int) -> set[str]:
    return set(
        (
            await session.execute(
                select(Sector.key)
                .join(SectorUnlock, SectorUnlock.sector_id == Sector.id)
                .where(SectorUnlock.country_id == country_id)
            )
        ).scalars()
    )


async def mint(
    session: AsyncSession,
    settings: EconomySettings,
    info: CountryInfo,
    *,
    amount: int,
    actor_id: int,
    reason: str,
    unlimited: bool,
    key: str | None,
) -> None:
    """Explicitly issue money to the treasury. Limited per cycle except for the bot owner."""
    if not unlimited:
        start, end = info.cycle_bounds(info.cycle_now())
        minted = await Ledger.sum_entries(
            session, info.currency_id, [LedgerEntryKind.MINT], start, end
        )
        cap = settings.max_mint_major_per_cycle * 10**info.decimals
        if minted + amount > cap:
            raise PermissionDenied(
                tr(
                    "Issuance limit per cycle: {limit} (already issued: {issued}).",
                    limit=info.fmt(cap),
                    issued=info.fmt(minted),
                )
            )
    await Ledger.post(
        session,
        LedgerEntryKind.MINT,
        [Leg(amount, LedgerEntryKind.MINT, None, info.treasury_id, memo=reason)],
        key=key,
        actor_id=actor_id,
        reason=reason,
    )


async def burn(
    session: AsyncSession,
    from_account: int,
    amount: int,
    *,
    actor_id: int | None,
    reason: str,
    key: str | None,
) -> None:
    await Ledger.post(
        session,
        LedgerEntryKind.BURN,
        [Leg(amount, LedgerEntryKind.BURN, from_account, None, memo=reason)],
        key=key,
        actor_id=actor_id,
        reason=reason,
    )
