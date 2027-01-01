"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The giveaways in the database. Changes are only saved here, and the runtime applies them in Discord, so
# the dashboard can do the same by changing the same columns.
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import msgspec
from sqlalchemy import (
    BigInteger,
    all_,
    and_,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from .errors import GiveawayError
from .i18n import tr
from .models import Activity, Entry, Giveaway, GiveawayGuild, Winner
from .options import Options, dump_options, load_options

MAX_ACTIVE = 25
"""Giveaways of a server that can be running, paused or scheduled at the same time."""


class Status(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    PAUSED = "paused"
    DRAWING = "drawing"
    """Nobody can enter anymore, and the winners are being chosen."""
    ANNOUNCING = "announcing"
    """The winners are saved, but the message was not sent yet."""
    ENDED = "ended"
    CANCELLED = "cancelled"


class WinnerStatus(StrEnum):
    WON = "won"
    PENDING = "pending"
    """They have to claim the prize."""
    CLAIMED = "claimed"
    EXPIRED = "expired"
    REROLL = "reroll"
    """Someone asked to replace them, and it was not done yet."""
    REPLACED = "replaced"


ACTIVE = (Status.SCHEDULED, Status.RUNNING, Status.PAUSED)
OPEN = (Status.RUNNING, Status.PAUSED)
FINISHED = (Status.DRAWING, Status.ANNOUNCING, Status.ENDED)
WINNING = (WinnerStatus.WON, WinnerStatus.PENDING, WinnerStatus.CLAIMED)


@dataclass(frozen=True)
class WinnerInfo:
    id: int
    user_id: int
    name: str
    status: WinnerStatus
    claim_by: datetime | None
    announced: bool

    @property
    def mention(self) -> str:
        return f"<@{self.user_id}>"


@dataclass(frozen=True)
class GiveawayInfo:
    """A copy of a giveaway, which can be used after closing the session."""

    id: int
    guild_id: int
    channel_id: int
    message_id: int | None
    announcement_id: int | None
    host_id: int
    status: Status
    prize: str
    description: str
    winners: int
    duration: int
    paused_left: int | None
    starts_at: datetime | None
    ends_at: datetime | None
    ended_at: datetime | None
    entries: int
    stale: bool
    problem: str | None
    options: Options
    chosen: list[WinnerInfo] = field(default_factory=list)
    """Everyone who has won, including the ones that were replaced."""

    @property
    def current(self) -> list[WinnerInfo]:
        """The winners that were not replaced."""
        return [winner for winner in self.chosen if winner.status in WINNING]

    @property
    def wait(self) -> int:
        """Seconds between when people can no longer enter and the end. A drop ends by itself."""
        return 0 if self.options.drop else self.options.wait

    @property
    def closes_at(self) -> datetime | None:
        """When people can no longer enter, if it is before the end."""
        if self.status != Status.RUNNING or self.ends_at is None or not self.wait:
            return None
        return self.ends_at - timedelta(seconds=self.wait)

    @property
    def closed(self) -> bool:
        """Whether it goes on, but nobody else can enter."""
        if self.status == Status.PAUSED:
            return 0 < (self.paused_left or 0) <= self.wait
        return self.closes_at is not None and self.closes_at <= _now()

    @property
    def url(self) -> str | None:
        if self.message_id is None:
            return None
        return f"https://discord.com/channels/{self.guild_id}/{self.channel_id}/{self.message_id}"


@dataclass(frozen=True)
class GuildSettings:
    manager_roles: frozenset[int] = frozenset()
    blocked_users: tuple[int, ...] = ()
    defaults: Options = field(default_factory=Options)


@dataclass(frozen=True)
class History:
    messages: int = 0
    voice: int = 0
    """Seconds in voice channels."""
    last_win: datetime | None = None


@dataclass(frozen=True)
class Totals:
    people: int
    tickets: int


def _now() -> datetime:
    return datetime.now(UTC)


def _info(row: Giveaway, winners: Iterable[Winner] = ()) -> GiveawayInfo:
    values = {
        name: getattr(row, name)
        for name in GiveawayInfo.__dataclass_fields__
        if name not in ("options", "chosen", "status")
    }
    return GiveawayInfo(
        **values,
        status=Status(row.status),
        options=load_options(row.options),
        chosen=[
            WinnerInfo(
                winner.id,
                winner.user_id,
                winner.name,
                WinnerStatus(winner.status),
                winner.claim_by,
                winner.announced,
            )
            for winner in winners
        ],
    )


async def _row(
    session: AsyncSession, giveaway_id: int, guild_id: int | None = None
) -> Giveaway:
    """Get a giveaway and lock it, so that nobody else changes it at the same time."""
    row = await session.scalar(
        select(Giveaway).where(Giveaway.id == giveaway_id).with_for_update()
    )
    if row is None or guild_id not in (None, row.guild_id):
        raise GiveawayError(tr("That giveaway does not exist anymore."))
    return row


# -- reading


async def get(giveaway_id: int, guild_id: int | None = None) -> GiveawayInfo:
    async with Database.acquire() as session:
        row = await session.get(Giveaway, giveaway_id)
        if row is None or guild_id not in (None, row.guild_id):
            raise GiveawayError(tr("That giveaway does not exist anymore."))
        winners = await session.scalars(
            select(Winner).where(Winner.giveaway_id == giveaway_id).order_by(Winner.id)
        )
        return _info(row, winners)


async def find_by_message(message_id: int, guild_id: int) -> int | None:
    async with Database.acquire() as session:
        return await session.scalar(
            select(Giveaway.id).where(
                Giveaway.guild_id == guild_id,
                or_(
                    Giveaway.message_id == message_id,
                    Giveaway.announcement_id == message_id,
                ),
            )
        )


async def list_guild(guild_id: int, *, limit: int = 100) -> list[GiveawayInfo]:
    """List the ones that can be seen in a server: first the active ones, and then the last ones that ended."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Giveaway)
            .where(Giveaway.guild_id == guild_id, Giveaway.status != Status.DRAFT)
            .order_by(
                Giveaway.status.in_(OPEN).desc(),
                (Giveaway.status == Status.SCHEDULED).desc(),
                func.coalesce(Giveaway.ended_at, Giveaway.created_at).desc(),
            )
            .limit(limit)
        )
        return [_info(row) for row in rows]


async def settings(guild_id: int) -> GuildSettings:
    async with Database.acquire() as session:
        row = await session.get(GiveawayGuild, guild_id)
        if row is None:
            return GuildSettings()
        return GuildSettings(
            frozenset(row.manager_roles),
            tuple(row.blocked_users),
            load_options(row.defaults),
        )


async def totals(giveaway_id: int) -> Totals:
    async with Database.acquire() as session:
        row = (
            await session.execute(
                select(func.count(), func.coalesce(func.sum(Entry.tickets), 0)).where(
                    Entry.giveaway_id == giveaway_id
                )
            )
        ).one()
        return Totals(int(row[0]), int(row[1]))


async def entries(giveaway_id: int) -> dict[int, int]:
    """The tickets of everyone who entered."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Entry.user_id, Entry.tickets).where(Entry.giveaway_id == giveaway_id)
        )
        return {user_id: tickets for user_id, tickets in rows}


async def entries_page(giveaway_id: int, page: int, size: int) -> list[tuple[int, int]]:
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Entry.user_id, Entry.tickets)
            .where(Entry.giveaway_id == giveaway_id)
            .order_by(Entry.created_at, Entry.user_id)
            .offset(page * size)
            .limit(size)
        )
        return [(user_id, tickets) for user_id, tickets in rows]


async def history(
    giveaway_id: int, guild_id: int, user_ids: Sequence[int]
) -> dict[int, History]:
    """What each person did during a giveaway, and when they won another one."""
    async with Database.acquire() as session:
        done = {
            user_id: (messages, voice)
            for user_id, messages, voice in await session.execute(
                select(Activity.user_id, Activity.messages, Activity.voice).where(
                    Activity.giveaway_id == giveaway_id, Activity.user_id.in_(user_ids)
                )
            )
        }
        wins = {
            user_id: when
            for user_id, when in await session.execute(
                select(Winner.user_id, func.max(Winner.created_at))
                .where(
                    Winner.guild_id == guild_id,
                    Winner.user_id.in_(user_ids),
                    Winner.giveaway_id != giveaway_id,
                    Winner.status.in_(WINNING),
                )
                .group_by(Winner.user_id)
            )
        }
    return {
        user: History(*done.get(user, (0, 0)), last_win=wins.get(user))
        for user in user_ids
    }


# -- settings


async def _guild_row(session: AsyncSession, guild_id: int) -> GiveawayGuild:
    await session.execute(
        insert(GiveawayGuild)
        .values(id=guild_id, manager_roles=[], blocked_users=[], defaults={})
        .on_conflict_do_nothing(index_elements=[GiveawayGuild.id])
    )
    return (
        await session.execute(
            select(GiveawayGuild).where(GiveawayGuild.id == guild_id).with_for_update()
        )
    ).scalar_one()


async def set_manager_roles(guild_id: int, roles: Iterable[int]) -> None:
    async with Database.acquire() as session:
        (await _guild_row(session, guild_id)).manager_roles = sorted(set(roles))


async def toggle_blocked(guild_id: int, user_ids: Iterable[int]) -> None:
    """Block the users that were not blocked, and unblock the rest."""
    async with Database.acquire() as session:
        row = await _guild_row(session, guild_id)
        row.blocked_users = sorted(set(row.blocked_users) ^ set(user_ids))


async def set_defaults(guild_id: int, options: Options | None) -> None:
    async with Database.acquire() as session:
        row = await _guild_row(session, guild_id)
        # The next ones can last less than the time to wait.
        row.defaults = (
            dump_options(msgspec.structs.replace(options, wait=0)) if options else {}
        )


# -- creating and editing


async def create(
    *,
    guild_id: int,
    channel_id: int,
    host_id: int,
    prize: str,
    duration: int,
    winners: int = 1,
    description: str = "",
    options: Options | None = None,
    status: Status = Status.DRAFT,
    starts_at: datetime | None = None,
) -> int:
    if options is None:
        options = (await settings(guild_id)).defaults
    async with Database.acquire() as session:
        if status in ACTIVE:
            await _check_limit(session, guild_id)
        row = Giveaway(
            guild_id=guild_id,
            channel_id=channel_id,
            host_id=host_id,
            status=status,
            prize=prize,
            description=description,
            winners=winners,
            duration=duration,
            starts_at=starts_at,
            options=dump_options(options),
        )
        session.add(row)
        await session.flush()
        return row.id


async def _check_limit(session: AsyncSession, guild_id: int) -> None:
    await _guild_row(
        session, guild_id
    )  # locks it, so that they are counted one at a time
    active = await session.scalar(
        select(func.count()).where(
            Giveaway.guild_id == guild_id, Giveaway.status.in_(ACTIVE)
        )
    )
    if (active or 0) >= MAX_ACTIVE:
        raise GiveawayError(
            tr(
                "This server already has {max} active giveaways. Wait for one to end, or cancel it.",
                max=MAX_ACTIVE,
            )
        )


async def edit(
    giveaway_id: int,
    guild_id: int,
    *,
    options: Mapping[str, Any] | None = None,
    time_left: int | None = None,
    starts_in: int | None = None,
    **values: Any,
) -> None:
    """Change a giveaway that has not ended. ``options`` only has the ones that change."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status not in (Status.DRAFT, *ACTIVE):
            raise GiveawayError(tr("This giveaway has already ended."))
        for name, value in values.items():
            setattr(row, name, value)
        if options is not None:
            current = load_options(row.options)
            for name, value in options.items():
                setattr(current, name, value)
            row.options = dump_options(current)
        if starts_in is not None and row.status in (Status.DRAFT, Status.SCHEDULED):
            row.starts_at = _now() + timedelta(seconds=starts_in) if starts_in else None
        if time_left is not None:
            if row.status == Status.PAUSED:
                row.paused_left = time_left
            elif row.status == Status.RUNNING:
                row.ends_at = _now() + timedelta(seconds=time_left)
            else:
                row.duration = time_left
        row.stale, row.problem = row.status in OPEN, None


async def launch(giveaway_id: int, guild_id: int, *, now: bool = False) -> None:
    """Schedule a draft. It starts right away if it does not have a date, or if ``now`` is set."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status == Status.DRAFT:
            await _check_limit(session, guild_id)
        elif row.status != Status.SCHEDULED:
            raise GiveawayError(tr("This giveaway has already started."))
        if now or row.starts_at is None or row.starts_at < _now():
            row.starts_at = _now()
        row.status, row.problem = Status.SCHEDULED, None


async def redraft(giveaway_id: int, guild_id: int) -> None:
    """Go back to a draft after failing to start, so that the problem can be solved."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status == Status.CANCELLED and row.message_id is None:
            row.status = Status.DRAFT
            row.starts_at = row.ended_at = None


async def end(giveaway_id: int, guild_id: int) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status not in OPEN:
            raise GiveawayError(tr("This giveaway is not running."))
        row.status, row.ends_at, row.paused_left = Status.RUNNING, _now(), None


async def pause(giveaway_id: int, guild_id: int) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status != Status.RUNNING or row.ends_at is None:
            raise GiveawayError(tr("This giveaway is not running."))
        row.paused_left = max(1, round((row.ends_at - _now()).total_seconds()))
        row.status, row.stale = Status.PAUSED, True


async def resume(giveaway_id: int, guild_id: int) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status != Status.PAUSED:
            raise GiveawayError(tr("This giveaway is not paused."))
        row.ends_at = _now() + timedelta(seconds=row.paused_left or 60)
        row.status, row.paused_left, row.stale = Status.RUNNING, None, True


async def cancel(giveaway_id: int, guild_id: int, problem: str | None = None) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status in FINISHED or row.status == Status.CANCELLED:
            raise GiveawayError(tr("This giveaway has already ended."))
        row.stale = row.message_id is not None and problem is None
        row.status, row.ended_at, row.problem = Status.CANCELLED, _now(), problem


async def remove(giveaway_id: int, guild_id: int) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status in (*OPEN, Status.DRAWING, Status.ANNOUNCING):
            raise GiveawayError(tr("End or cancel this giveaway before deleting it."))
        await session.delete(row)


async def copy(giveaway_id: int, guild_id: int, host_id: int) -> int:
    """Create a draft with the same settings."""
    found = await get(giveaway_id, guild_id)
    return await create(
        guild_id=guild_id,
        channel_id=found.channel_id,
        host_id=host_id,
        prize=found.prize,
        description=found.description,
        winners=found.winners,
        duration=found.duration,
        options=found.options,
    )


async def reroll(giveaway_id: int, guild_id: int, winner_ids: Sequence[int]) -> None:
    """Ask to replace some winners."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id, guild_id)
        if row.status != Status.ENDED:
            raise GiveawayError(
                tr("The winners can be changed when the giveaway ends.")
            )
        await session.execute(
            update(Winner)
            .where(
                Winner.giveaway_id == giveaway_id,
                Winner.id.in_(winner_ids),
                Winner.status.in_(WINNING),
            )
            .values(status=WinnerStatus.REROLL)
        )


# -- taking part


async def enter(giveaway_id: int, user_id: int, tickets: int) -> bool:
    """Enter someone, or update their tickets. Returns whether they had not entered."""
    async with Database.acquire() as session:
        # Closing the giveaway waits for this, so nobody can be left out after entering.
        status = await session.scalar(
            select(Giveaway.status)
            .where(Giveaway.id == giveaway_id)
            .with_for_update(read=True)
        )
        if status != Status.RUNNING:
            raise GiveawayError(tr("This giveaway is not open."))
        added = await session.scalar(
            insert(Entry)
            .values(giveaway_id=giveaway_id, user_id=user_id, tickets=tickets)
            .on_conflict_do_nothing()
            .returning(Entry.user_id)
        )
        if added is None:
            await session.execute(
                update(Entry)
                .where(Entry.giveaway_id == giveaway_id, Entry.user_id == user_id)
                .values(tickets=tickets)
            )
        return added is not None


async def leave(giveaway_id: int, user_id: int) -> bool:
    async with Database.acquire() as session:
        status = await session.scalar(
            select(Giveaway.status)
            .where(Giveaway.id == giveaway_id)
            .with_for_update(read=True)
        )
        if status not in OPEN:
            raise GiveawayError(tr("This giveaway has already ended."))
        removed = await session.scalar(
            delete(Entry)
            .where(Entry.giveaway_id == giveaway_id, Entry.user_id == user_id)
            .returning(Entry.user_id)
        )
        return removed is not None


async def forget_member(guild_id: int, user_id: int) -> list[int]:
    """Remove someone who left the server from its open giveaways. Returns which ones."""
    async with Database.acquire() as session:
        return list(
            await session.scalars(
                delete(Entry)
                .where(
                    Entry.user_id == user_id,
                    Entry.giveaway_id.in_(
                        select(Giveaway.id).where(
                            Giveaway.guild_id == guild_id, Giveaway.status.in_(OPEN)
                        )
                    ),
                )
                .returning(Entry.giveaway_id)
            )
        )


async def catch_drop(giveaway_id: int, winner: NewWinner) -> tuple[bool, int]:
    """Win a drop if there are prizes left. Returns whether they won now, and how many are left."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        if row.status != Status.RUNNING:
            raise GiveawayError(tr("This giveaway is not open."))
        taken = set(
            await session.scalars(
                select(Winner.user_id).where(Winner.giveaway_id == giveaway_id)
            )
        )
        left = row.winners - len(taken)
        if winner.user_id in taken or left <= 0:
            return False, left
        session.add(winner.row(row, _now()))
        await session.execute(
            insert(Entry)
            .values(giveaway_id=giveaway_id, user_id=winner.user_id, tickets=1)
            .on_conflict_do_nothing()
        )
        row.entries, row.stale = len(taken) + 1, True
        if left == 1:
            row.status, row.ended_at = Status.ANNOUNCING, _now()
        return True, left - 1


async def claim(giveaway_id: int, user_id: int) -> WinnerStatus | None:
    """Claim a prize. Returns the status they had, or ``None`` if they did not win."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        winner = await session.scalar(
            select(Winner)
            .where(Winner.giveaway_id == giveaway_id, Winner.user_id == user_id)
            .with_for_update()
        )
        if winner is None:
            return None
        before = WinnerStatus(winner.status)
        late = winner.claim_by is not None and winner.claim_by <= _now()
        if before == WinnerStatus.PENDING:
            if late:
                return WinnerStatus.EXPIRED
            winner.status, row.stale = WinnerStatus.CLAIMED, True
        return before


async def add_activity(
    messages: Mapping[tuple[int, int], int], voice: Mapping[tuple[int, int], int]
) -> None:
    """Add up the messages and the seconds in voice of each person, by giveaway and user."""
    keys = sorted({*messages, *voice})
    async with Database.acquire() as session:
        # A giveaway could have been deleted since then.
        ids = set(
            await session.scalars(
                select(Giveaway.id).where(Giveaway.id.in_({key[0] for key in keys}))
            )
        )
        values = [
            {
                "giveaway_id": key[0],
                "user_id": key[1],
                "messages": messages.get(key, 0),
                "voice": voice.get(key, 0),
            }
            for key in keys
            if key[0] in ids
        ]
        for start in range(0, len(values), 1000):
            statement = insert(Activity).values(values[start : start + 1000])
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[Activity.giveaway_id, Activity.user_id],
                    set_={
                        "messages": Activity.messages + statement.excluded.messages,
                        "voice": Activity.voice + statement.excluded.voice,
                    },
                )
            )


# -- used by the runtime


@dataclass(frozen=True)
class NewWinner:
    user_id: int
    name: str
    claim_seconds: int = 0

    def row(self, giveaway: Giveaway, now: datetime) -> Winner:
        waits = self.claim_seconds > 0
        return Winner(
            giveaway_id=giveaway.id,
            guild_id=giveaway.guild_id,
            user_id=self.user_id,
            name=self.name[:100],
            status=WinnerStatus.PENDING if waits else WinnerStatus.WON,
            claim_by=now + timedelta(seconds=self.claim_seconds) if waits else None,
            created_at=now,
        )


@dataclass(frozen=True)
class Pending:
    ids: list[int]
    """Giveaways with something to do now."""
    next_at: datetime | None
    """When there will be something else to do."""


def _overdue(now: datetime) -> Any:
    return and_(Winner.status == WinnerStatus.PENDING, Winner.claim_by <= now)


async def pending(now: datetime, off: Collection[int] = ()) -> Pending:
    """What has to be done, except in the servers that turned off the module."""
    to_replace = or_(
        Winner.status == WinnerStatus.REROLL, _overdue(now), Winner.announced.is_(False)
    )
    async with Database.acquire() as session:
        ids = await session.scalars(
            select(Giveaway.id).where(
                Giveaway.guild_id != all_(literal([*off], ARRAY(BigInteger))),
                or_(
                    and_(
                        Giveaway.status == Status.SCHEDULED, Giveaway.starts_at <= now
                    ),
                    and_(Giveaway.status == Status.RUNNING, Giveaway.ends_at <= now),
                    Giveaway.status.in_((Status.DRAWING, Status.ANNOUNCING)),
                    Giveaway.stale,
                    and_(
                        Giveaway.status == Status.ENDED,
                        exists().where(Winner.giveaway_id == Giveaway.id, to_replace),
                    ),
                ),
            )
        )
        dates = [
            await session.scalar(
                select(func.min(Giveaway.starts_at)).where(
                    Giveaway.status == Status.SCHEDULED, Giveaway.starts_at > now
                )
            ),
            await session.scalar(
                select(func.min(Giveaway.ends_at)).where(
                    Giveaway.status == Status.RUNNING, Giveaway.ends_at > now
                )
            ),
            await session.scalar(
                select(func.min(Winner.claim_by)).where(
                    Winner.status == WinnerStatus.PENDING, Winner.claim_by > now
                )
            ),
        ]
        return Pending(list(ids), min(filter(None, dates), default=None))


@dataclass(frozen=True)
class Watched:
    """What the bot has to look at in Discord, for the open giveaways."""

    counting: dict[int, dict[int, frozenset[int]]]
    """The giveaways that count messages, by server, with the channels where they do."""
    voice: dict[int, set[int]]
    """The giveaways that count the time in voice channels, by server."""
    messages: frozenset[int]
    """The messages of the giveaways."""
    closing: dict[int, tuple[int, datetime]] = field(default_factory=dict)
    """The server of the giveaways where people can only enter until a date, and that date."""


async def watched() -> Watched:
    counting: dict[int, dict[int, frozenset[int]]] = {}
    voice: dict[int, set[int]] = {}
    closing: dict[int, tuple[int, datetime]] = {}
    messages = set()
    async with Database.acquire() as session:
        rows = await session.execute(select(Giveaway).where(Giveaway.status.in_(OPEN)))
        for row in rows.scalars():
            info = _info(row)
            guild_id, giveaway_id, found = info.guild_id, info.id, info.options
            if info.message_id is not None:
                messages.add(info.message_id)
            if info.closes_at is not None:
                closing[giveaway_id] = guild_id, info.closes_at
            if found.messages:
                channels = frozenset(found.message_channels)
                counting.setdefault(guild_id, {})[giveaway_id] = channels
            if found.voice:
                voice.setdefault(guild_id, set()).add(giveaway_id)
    return Watched(counting, voice, frozenset(messages), closing)


async def started(
    giveaway_id: int, message_id: int, starts_at: datetime, ends_at: datetime
) -> bool:
    """Save that the message was sent. Returns ``False`` if it was cancelled in the meantime."""
    async with Database.acquire() as session:
        with suppress(GiveawayError):
            row = await _row(session, giveaway_id)
            row.message_id = message_id
            if row.status == Status.SCHEDULED:
                row.status, row.starts_at, row.ends_at = (
                    Status.RUNNING,
                    starts_at,
                    ends_at,
                )
                return True
            row.stale = True
        return False


async def close(giveaway_id: int) -> bool:
    """Stop accepting entries before the draw."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        if row.status == Status.RUNNING and row.ends_at and row.ends_at <= _now():
            row.status = Status.DRAWING
        return row.status == Status.DRAWING


async def save_winners(giveaway_id: int, winners: Sequence[NewWinner]) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        if row.status != Status.DRAWING:
            return
        now = _now()
        session.add_all([winner.row(row, now) for winner in winners])
        row.entries = (
            await session.scalar(
                select(func.count()).where(Entry.giveaway_id == giveaway_id)
            )
            or 0
        )
        row.status, row.ended_at, row.stale = Status.ANNOUNCING, now, True


async def announced(
    giveaway_id: int, message_id: int | None, winner_ids: Sequence[int]
) -> None:
    """Save that the winners were told, and schedule the next giveaway if it repeats."""
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        row.announcement_id = message_id or row.announcement_id
        await session.execute(
            update(Winner).where(Winner.id.in_(winner_ids)).values(announced=True)
        )
        if row.status != Status.ANNOUNCING:
            return
        row.status = Status.ENDED
        repeat = load_options(row.options).repeat
        if repeat and row.starts_at is not None:
            session.add(
                Giveaway(
                    guild_id=row.guild_id,
                    channel_id=row.channel_id,
                    host_id=row.host_id,
                    status=Status.SCHEDULED,
                    prize=row.prize,
                    description=row.description,
                    winners=row.winners,
                    duration=row.duration,
                    starts_at=max(row.starts_at + timedelta(seconds=repeat), _now()),
                    options=row.options,
                )
            )


async def replace(
    giveaway_id: int, old: Sequence[WinnerInfo], new: Sequence[NewWinner]
) -> None:
    async with Database.acquire() as session:
        row = await _row(session, giveaway_id)
        for winner in old:
            await session.execute(
                update(Winner)
                .where(Winner.id == winner.id)
                .values(
                    status=WinnerStatus.REPLACED
                    if winner.status == WinnerStatus.REROLL
                    else WinnerStatus.EXPIRED
                )
            )
        now = _now()
        session.add_all([winner.row(row, now) for winner in new])
        row.stale = True


async def set_stale(giveaway_id: int, stale: bool) -> None:
    """Mark whether the message has to be edited.

    It is unmarked before editing the message, so that anything that changes meanwhile marks it again.
    """
    async with Database.acquire() as session:
        await session.execute(
            update(Giveaway).where(Giveaway.id == giveaway_id).values(stale=stale)
        )


async def update_count(giveaway_id: int) -> None:
    amount = (
        select(func.count()).where(Entry.giveaway_id == giveaway_id).scalar_subquery()
    )
    async with Database.acquire() as session:
        await session.execute(
            update(Giveaway).where(Giveaway.id == giveaway_id).values(entries=amount)
        )


async def set_problem(giveaway_id: int, problem: str) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Giveaway)
            .where(Giveaway.id == giveaway_id)
            .values(problem=problem[:200])
        )


async def purge(now: datetime) -> None:
    """Delete what is no longer needed."""
    old = select(Giveaway.id).where(
        Giveaway.status.in_((Status.ENDED, Status.CANCELLED)),
        Giveaway.ended_at < now - timedelta(days=30),
    )
    async with Database.acquire() as session:
        await session.execute(
            delete(Giveaway).where(
                Giveaway.status == Status.DRAFT,
                Giveaway.created_at < now - timedelta(days=2),
            )
        )
        for table in (Entry, Activity):
            await session.execute(delete(table).where(table.giveaway_id.in_(old)))
        await session.execute(
            delete(Giveaway).where(
                Giveaway.status.in_((Status.ENDED, Status.CANCELLED)),
                Giveaway.ended_at < now - timedelta(days=365),
            )
        )
