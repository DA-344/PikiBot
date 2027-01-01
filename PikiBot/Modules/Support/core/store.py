"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The tickets in the database, which is what decides their state. Every change goes through here, whether it
# comes from Discord or from the dashboard, and ``runtime.py`` shows it in the threads.
from __future__ import annotations

from collections.abc import AsyncGenerator, Collection, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    all_,
    and_,
    case,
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

from .errors import SupportError
from .i18n import N_
from .models import (
    Action,
    Agent,
    Department,
    Note,
    Panel,
    Participant,
    SupportGuild,
    Ticket,
    TicketEvent,
    TicketMessage,
)
from .options import Options, Priority, load_options

MAX_TAGS = 10
MAX_PARTICIPANTS = 20
MAX_NOTE = 4000
MAX_ATTEMPTS = 5
_KEPT = timedelta(days=365)
"""How long the tickets are kept after closing them, without their conversation."""


class Status(StrEnum):
    CREATING = "creating"
    """The number is reserved, but the thread does not exist yet. Nobody sees these."""
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_REQUESTER = "waiting_requester"
    WAITING_SUPPORT = "waiting_support"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"


ACTIVE = (
    Status.OPEN,
    Status.IN_PROGRESS,
    Status.WAITING_REQUESTER,
    Status.WAITING_SUPPORT,
    Status.ESCALATED,
)
"""Someone still has something to do."""
FINISHED = (Status.RESOLVED, Status.CLOSED)


@dataclass(frozen=True)
class Actor:
    """Someone who does something, with what they can do right now in the server."""

    id: int
    name: str
    manager: bool = False
    """Whether they can manage the server, and so every ticket."""
    departments: frozenset[int] = frozenset()
    """Where they are agents."""

    def is_staff(self, department_id: int | None) -> bool:
        return self.manager or department_id in self.departments


@dataclass(frozen=True)
class DepartmentInfo:
    id: int
    guild_id: int
    name: str
    description: str
    emoji: str
    channel_id: int
    agent_roles: frozenset[int]
    agent_users: frozenset[int]
    enabled: bool
    options: Options
    problem: str | None

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.name}" if self.emoji else self.name

    def has_agent(self, user_id: int, roles: Collection[int]) -> bool:
        return user_id in self.agent_users or not self.agent_roles.isdisjoint(roles)


@dataclass(frozen=True)
class PanelInfo:
    id: int
    guild_id: int
    channel_id: int
    title: str
    description: str
    color: int
    menu: bool
    departments: list[int]
    enabled: bool
    removed: bool
    message_id: int | None
    message_channel_id: int | None


@dataclass(frozen=True)
class TicketInfo:
    """A copy of a ticket, which can be used after closing the session."""

    id: int
    guild_id: int
    number: int
    department_id: int | None
    requester_id: int
    requester_name: str
    channel_id: int
    thread_id: int | None
    header_id: int | None
    subject: str
    answers: list[list[str]]
    status: Status
    priority: Priority
    assignee_id: int | None
    assignee_name: str | None
    tags: list[str]
    created_at: datetime
    active_at: datetime
    first_response_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    erased_at: datetime | None
    locked: bool
    stale: bool
    problem: str | None
    department: DepartmentInfo | None = None
    participants: dict[int, str] = field(default_factory=dict)

    @property
    def tag(self) -> str:
        return f"#{self.number:04}"

    @property
    def url(self) -> str | None:
        if self.thread_id is None:
            return None
        return f"https://discord.com/channels/{self.guild_id}/{self.thread_id}"


@dataclass(frozen=True)
class MessageInfo:
    """A message of Discord that has to be copied."""

    id: int
    author_id: int
    author_name: str
    content: str
    attachments: list[dict[str, Any]]
    created_at: datetime
    edited_at: datetime | None = None


@dataclass(frozen=True)
class ActionInfo:
    id: int
    guild_id: int
    ticket_id: int
    actor_id: int
    kind: str
    data: dict[str, Any]
    attempts: int
    created_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


def _is_on(column: Any, off: Collection[int]) -> Any:
    """Exclude the servers that turned off the module."""
    return column != all_(literal([*off], ARRAY(BigInteger)))


def _department(row: Department) -> DepartmentInfo:
    return DepartmentInfo(
        row.id,
        row.guild_id,
        row.name,
        row.description,
        row.emoji,
        row.channel_id,
        frozenset(row.agent_roles),
        frozenset(row.agent_users),
        row.enabled,
        load_options(row.options),
        row.problem,
    )


def _panel(row: Panel) -> PanelInfo:
    return PanelInfo(
        **{name: getattr(row, name) for name in PanelInfo.__dataclass_fields__}
    )


async def _info(session: AsyncSession, row: Ticket) -> TicketInfo:
    values = {
        name: getattr(row, name)
        for name in TicketInfo.__dataclass_fields__
        if name not in ("department", "participants", "status", "priority")
    }
    department = (
        await session.get(Department, row.department_id) if row.department_id else None
    )
    people = await session.execute(
        select(Participant.user_id, Participant.name).where(
            Participant.ticket_id == row.id
        )
    )
    return TicketInfo(
        **values,
        status=Status(row.status),
        priority=Priority(row.priority),
        department=_department(department) if department else None,
        participants={user_id: name for user_id, name in people},
    )


def _missing() -> SupportError:
    return SupportError(N_("That ticket does not exist anymore."))


async def _row(
    session: AsyncSession, ticket_id: int, guild_id: int | None = None
) -> Ticket:
    """Get a ticket and lock it, so that nobody else changes it at the same time."""
    row = await session.scalar(
        select(Ticket).where(Ticket.id == ticket_id).with_for_update()
    )
    if row is None or guild_id not in (None, row.guild_id):
        raise _missing()
    return row


def _event(
    session: AsyncSession,
    row: Ticket,
    actor: Actor | None,
    kind: str,
    before: object = None,
    after: object = None,
) -> None:
    session.add(
        TicketEvent(
            ticket_id=row.id,
            kind=kind,
            actor_id=actor.id if actor else None,
            actor_name=actor.name[:100] if actor else None,
            before=str(before)[:200] if before is not None else None,
            after=str(after)[:200] if after is not None else None,
        )
    )


# -- the configuration


async def departments(guild_id: int | None = None) -> list[DepartmentInfo]:
    """The departments of a server, or of all of them."""
    query = select(Department).order_by(Department.id)
    if guild_id is not None:
        query = query.where(Department.guild_id == guild_id)
    async with Database.acquire() as session:
        return [_department(row) for row in await session.scalars(query)]


async def set_department_problem(department_id: int, problem: str | None) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Department)
            .where(
                Department.id == department_id,
                Department.problem.is_distinct_from(problem),
            )
            .values(problem=problem)
        )


async def panel(panel_id: int, guild_id: int) -> PanelInfo | None:
    async with Database.acquire() as session:
        row = await session.get(Panel, panel_id)
        return _panel(row) if row is not None and row.guild_id == guild_id else None


async def stale_panels(off: Collection[int] = ()) -> list[PanelInfo]:
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Panel).where(Panel.stale, _is_on(Panel.guild_id, off)).limit(20)
        )
        return [_panel(row) for row in rows]


async def start_publishing(panel_id: int) -> None:
    # Before reading it again, so that a change made in the meantime is not missed.
    async with Database.acquire() as session:
        await session.execute(
            update(Panel).where(Panel.id == panel_id).values(stale=False)
        )


async def published(
    panel_id: int,
    message: tuple[int, int] | None,
    problem: str | None = None,
    *,
    retry: bool = False,
) -> None:
    """Save the channel and the ID of the message, or why it could not be sent."""
    values: dict[str, Any] = {"problem": problem}
    if message is not None:
        values |= {"message_channel_id": message[0], "message_id": message[1]}
    if retry:
        values["stale"] = True
    async with Database.acquire() as session:
        await session.execute(
            update(Panel).where(Panel.id == panel_id).values(**values)
        )


async def remove_panel(panel_id: int) -> None:
    async with Database.acquire() as session:
        await session.execute(delete(Panel).where(Panel.id == panel_id))


async def set_team(
    department_id: int, guild_id: int, user_ids: Collection[int]
) -> DepartmentInfo:
    """Choose the people of a department who do not need a role."""
    async with Database.acquire() as session:
        row = await session.get(Department, department_id, with_for_update=True)
        if row is None or row.guild_id != guild_id:
            raise SupportError(N_("That department does not exist anymore."))
        row.agent_users = sorted(user_ids)
        await session.flush()
        return _department(row)


# -- the agents


async def agents(guild_id: int) -> dict[int, frozenset[int]]:
    """The departments of each agent."""
    found: dict[int, set[int]] = {}
    async with Database.acquire() as session:
        for user_id, department_id in await session.execute(
            select(Agent.user_id, Agent.department_id).where(Agent.guild_id == guild_id)
        ):
            found.setdefault(user_id, set()).add(department_id)
    return {user_id: frozenset(items) for user_id, items in found.items()}


async def department_agents(department_id: int, limit: int) -> list[int]:
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Agent.user_id)
            .where(Agent.department_id == department_id)
            .order_by(Agent.user_id)
            .limit(limit)
        )
        return list(rows)


async def set_agent(
    guild_id: int, user_id: int, name: str, department_ids: Collection[int]
) -> list[int]:
    """Save where someone is an agent. Returns the active tickets they cannot see anymore."""
    async with Database.acquire() as session:
        await session.execute(
            delete(Agent).where(
                Agent.guild_id == guild_id,
                Agent.user_id == user_id,
                Agent.department_id.not_in(department_ids),
            )
        )
        if department_ids:
            # One of them could have just been deleted.
            existing = await session.scalars(
                select(Department.id).where(
                    Department.id.in_(department_ids), Department.guild_id == guild_id
                )
            )
            rows = [
                {
                    "department_id": department_id,
                    "user_id": user_id,
                    "guild_id": guild_id,
                    "name": name[:100],
                }
                for department_id in existing
            ]
            if rows:
                statement = insert(Agent).values(rows)
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[Agent.department_id, Agent.user_id],
                        set_={"name": statement.excluded.name},
                        where=Agent.name != statement.excluded.name,
                    )
                )
        lost = or_(
            Ticket.department_id.is_(None), Ticket.department_id.not_in(department_ids)
        )
        tickets = await session.scalars(
            select(Ticket)
            .where(
                Ticket.guild_id == guild_id,
                Ticket.assignee_id == user_id,
                Ticket.status.in_(ACTIVE),
                lost,
            )
            .with_for_update()
        )
        for row in tickets:
            _event(session, row, None, "assigned", row.assignee_name)
            row.assignee_id = row.assignee_name = None
            row.stale = True
        rows = await session.scalars(
            select(Ticket.id).where(
                Ticket.guild_id == guild_id,
                Ticket.status.in_(ACTIVE),
                Ticket.requester_id != user_id,
                ~exists().where(
                    Participant.ticket_id == Ticket.id, Participant.user_id == user_id
                ),
                lost,
            )
        )
        return list(rows)


async def member_left(guild_id: int, user_id: int) -> None:
    """Write down that whoever opened some tickets is not in the server anymore."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Ticket).where(
                Ticket.guild_id == guild_id,
                Ticket.requester_id == user_id,
                Ticket.status.in_(ACTIVE),
            )
        )
        for row in rows:
            _event(session, row, None, "requester_left", row.requester_name)


# -- reading tickets


async def get(ticket_id: int, guild_id: int | None = None) -> TicketInfo:
    async with Database.acquire() as session:
        row = await session.get(Ticket, ticket_id)
        if row is None or guild_id not in (None, row.guild_id):
            raise _missing()
        return await _info(session, row)


async def of_requester(guild_id: int, user_id: int, limit: int) -> list[TicketInfo]:
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Ticket)
            .where(
                Ticket.guild_id == guild_id,
                Ticket.requester_id == user_id,
                Ticket.status != Status.CREATING,
                Ticket.erased_at.is_(None),
            )
            .order_by((Ticket.status == Status.CLOSED), Ticket.active_at.desc())
            .limit(limit)
        )
        return [await _info(session, row) for row in rows.all()]


async def threads() -> dict[int, int]:
    """The threads whose messages have to be copied, with their tickets."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Ticket.thread_id, Ticket.id).where(
                Ticket.thread_id.is_not(None), Ticket.status != Status.CLOSED
            )
        )
        return {thread_id: ticket_id for thread_id, ticket_id in rows if thread_id}


async def last_messages(guild_id: int) -> dict[int, tuple[int, int]]:
    """The threads of a server, with their tickets and the last message that was seen."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Ticket.thread_id, Ticket.id, Ticket.last_message_id).where(
                Ticket.guild_id == guild_id,
                Ticket.thread_id.is_not(None),
                Ticket.status != Status.CLOSED,
            )
        )
        return {thread: (ticket, last or 0) for thread, ticket, last in rows if thread}


# -- opening


def _set_targets(row: Ticket, options: Options | None) -> None:
    """Work out again when the team has to answer, and when it has to be solved."""
    target = options.targets.get(Priority(row.priority)) if options else None
    now = _now()
    paused = timedelta(seconds=row.paused_seconds or 0)
    row.response_due = row.resolution_due = None
    if target is not None and target.response:
        row.response_due = row.created_at + timedelta(minutes=target.response)
    if target is not None and target.resolution:
        row.resolution_due = (
            row.created_at + timedelta(minutes=target.resolution) + paused
        )
    due = {"response": row.response_due, "resolution": row.resolution_due}
    # If there is more time now, missing it is announced again.
    row.alerted = [
        name for name in row.alerted or [] if (when := due[name]) and when <= now
    ]


async def _choose_agent(
    session: AsyncSession, department: DepartmentInfo, requester_id: int
) -> Agent | None:
    if department.options.assign == "manual":
        return None
    # Two tickets at the same time have to take turns to choose.
    await session.execute(
        select(Department.id).where(Department.id == department.id).with_for_update()
    )
    query = select(Agent).where(
        Agent.department_id == department.id, Agent.user_id != requester_id
    )
    last = Agent.assigned_at.asc().nulls_first()
    if department.options.assign == "least_active":
        active = (
            select(func.count())
            .where(
                Ticket.guild_id == department.guild_id,
                Ticket.assignee_id == Agent.user_id,
                Ticket.status.in_((Status.CREATING, *ACTIVE)),
            )
            .scalar_subquery()
        )
        query = query.order_by(active, last, Agent.user_id)
    else:
        query = query.order_by(last, Agent.user_id)
    agent = await session.scalar(query.limit(1))
    if agent is not None:
        agent.assigned_at = _now()
    return agent


async def reserve(
    department: DepartmentInfo,
    *,
    requester_id: int,
    requester_name: str,
    source_id: int,
    subject: str,
    answers: list[list[str]],
) -> TicketInfo:
    """Reserve the number of a ticket before creating its thread."""
    async with Database.acquire() as session:
        # It locks the row of the server, so tickets are counted and created one at a time.
        number = await session.scalar(
            insert(SupportGuild)
            .values(id=department.guild_id, last_number=1)
            .on_conflict_do_update(
                index_elements=[SupportGuild.id],
                set_={"last_number": SupportGuild.last_number + 1},
            )
            .returning(SupportGuild.last_number)
        )
        if await session.scalar(select(Ticket.id).where(Ticket.source_id == source_id)):
            raise SupportError(N_("That ticket was already created."))
        active = await session.scalar(
            select(func.count()).where(
                Ticket.guild_id == department.guild_id,
                Ticket.department_id == department.id,
                Ticket.requester_id == requester_id,
                Ticket.status.in_((Status.CREATING, *ACTIVE)),
            )
        )
        if (active or 0) >= department.options.max_open:
            raise SupportError(
                N_(
                    "You already have an open ticket about this. Use `/ticket open` to find it."
                )
            )
        agent = await _choose_agent(session, department, requester_id)
        now = _now()
        row = Ticket(
            guild_id=department.guild_id,
            number=number,
            department_id=department.id,
            requester_id=requester_id,
            requester_name=requester_name[:100],
            source_id=source_id,
            channel_id=department.channel_id,
            subject=subject,
            answers=answers,
            status=Status.CREATING,
            priority=department.options.priority,
            assignee_id=agent.user_id if agent else None,
            assignee_name=agent.name if agent else None,
            tags=[],
            alerted=[],
            paused_seconds=0,
            created_at=now,
            active_at=now,
        )
        _set_targets(row, department.options)
        session.add(row)
        await session.flush()
        return await _info(session, row)


async def opened(ticket_id: int, thread_id: int, header_id: int) -> TicketInfo:
    """The thread is ready, so now the ticket exists for everybody."""
    async with Database.acquire() as session:
        row = await _row(session, ticket_id)
        row.thread_id, row.header_id, row.status = thread_id, header_id, Status.OPEN
        actor = Actor(row.requester_id, row.requester_name)
        _event(session, row, actor, "created")
        if row.assignee_id is not None:
            _event(session, row, None, "assigned", None, row.assignee_name)
        await session.flush()
        return await _info(session, row)


async def discard(ticket_id: int) -> None:
    """Forget a ticket whose thread could not be created."""
    async with Database.acquire() as session:
        await session.execute(
            delete(Ticket).where(
                Ticket.id == ticket_id, Ticket.status == Status.CREATING
            )
        )


async def unfinished(before: datetime) -> list[TicketInfo]:
    """The ones that were being created when the bot stopped."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Ticket).where(
                Ticket.status == Status.CREATING, Ticket.created_at < before
            )
        )
        return [await _info(session, row) for row in rows.all()]


# -- changing


@asynccontextmanager
async def _change(
    ticket_id: int,
    guild_id: int,
    actor: Actor | None,
    *,
    requester: bool = False,
    closed: bool = False,
    shown: bool = True,
) -> AsyncGenerator[tuple[AsyncSession, Ticket]]:
    """Change a ticket, after checking that someone can.

    ``requester`` lets whoever opened it do it too, and ``closed`` lets it be done after closing it.
    ``shown`` is for what can be seen in the thread, which has to be updated.
    """
    async with Database.acquire() as session:
        row = await _row(session, ticket_id, guild_id)
        if row.status == Status.CREATING:
            raise _missing()
        if (
            actor is not None
            and not actor.is_staff(row.department_id)
            and not (requester and actor.id == row.requester_id)
        ):
            raise SupportError(N_("Only the support team can do this."))
        if row.status == Status.CLOSED and not closed:
            raise SupportError(N_("This ticket is closed. Reopen it first."))
        row.stale = row.stale or shown
        yield session, row


def _set_status(
    session: AsyncSession, row: Ticket, actor: Actor | None, status: Status
) -> None:
    if row.status == status:
        return
    now = _now()
    if row.paused_at is not None:
        waited = now - row.paused_at
        row.paused_seconds += int(waited.total_seconds())
        if row.resolution_due is not None:
            row.resolution_due += waited
        row.paused_at = None
    if status in (Status.WAITING_REQUESTER, *FINISHED):
        row.paused_at = now
    if status in FINISHED:
        row.resolved_at = row.resolved_at or now
    else:
        row.resolved_at = None
    row.closed_at = now if status == Status.CLOSED else None
    _event(session, row, actor, "status", row.status, status)
    row.status = status
    row.active_at = now


async def set_status(
    ticket_id: int, guild_id: int, actor: Actor | None, status: Status
) -> TicketInfo:
    if status == Status.CREATING:
        raise SupportError(N_("That cannot be done."))
    # Whoever opened it can say that it is solved, or that it is not.
    own = status in (*FINISHED, Status.WAITING_SUPPORT)
    async with _change(ticket_id, guild_id, actor, requester=own, closed=True) as (
        session,
        row,
    ):
        if row.erased_at is not None:
            raise SupportError(
                N_(
                    "The conversation of this ticket was already deleted. Open a new one."
                )
            )
        _set_status(session, row, actor, status)
        await session.flush()
        return await _info(session, row)


async def _eligible(
    session: AsyncSession, row: Ticket, user_id: int, name: str | None = None
) -> str:
    """The name of an agent who can be assigned."""
    found = await session.scalar(
        select(Agent.name).where(
            Agent.department_id == row.department_id, Agent.user_id == user_id
        )
    )
    if found is None and name is None:
        raise SupportError(N_("That person is not an agent of this department."))
    return found or name or ""


async def claim(ticket_id: int, guild_id: int, actor: Actor) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        if row.assignee_id == actor.id:
            raise SupportError(N_("This ticket is already yours."))
        if row.assignee_id is not None:
            raise SupportError(
                N_(
                    "Someone else has already claimed this ticket. It can still be assigned to you."
                )
            )
        # A manager can claim it without being an agent.
        await _assign(
            session,
            row,
            actor,
            actor.id,
            await _eligible(session, row, actor.id, actor.name),
        )
        return await _info(session, row)


async def _assign(
    session: AsyncSession,
    row: Ticket,
    actor: Actor | None,
    user_id: int | None,
    name: str | None,
) -> None:
    if row.assignee_id == user_id:
        return
    _event(session, row, actor, "assigned", row.assignee_name, name)
    row.assignee_id, row.assignee_name = user_id, name
    if user_id is not None and row.status == Status.OPEN:
        _set_status(session, row, actor, Status.IN_PROGRESS)
    await session.flush()


async def assign(
    ticket_id: int, guild_id: int, actor: Actor, user_id: int | None
) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        name = await _eligible(session, row, user_id) if user_id is not None else None
        await _assign(session, row, actor, user_id, name)
        return await _info(session, row)


async def _options(session: AsyncSession, row: Ticket) -> Options | None:
    if row.department_id is None:
        return None
    raw = await session.scalar(
        select(Department.options).where(Department.id == row.department_id)
    )
    return load_options(raw)


async def set_priority(
    ticket_id: int, guild_id: int, actor: Actor, priority: Priority
) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        if row.priority != priority:
            _event(session, row, actor, "priority", row.priority, priority)
            row.priority = priority
            _set_targets(row, await _options(session, row))
            await session.flush()
        return await _info(session, row)


async def transfer(
    ticket_id: int, guild_id: int, actor: Actor, department_id: int
) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        target = await session.get(Department, department_id)
        if target is None or target.guild_id != guild_id or not target.enabled:
            raise SupportError(N_("That department is not available."))
        if row.department_id != department_id:
            before = await _info(session, row)
            _event(
                session,
                row,
                actor,
                "department",
                before.department.name if before.department else None,
                target.name,
            )
            row.department_id = department_id
            if row.assignee_id is not None:
                still = await session.scalar(
                    select(Agent.user_id).where(
                        Agent.department_id == department_id,
                        Agent.user_id == row.assignee_id,
                    )
                )
                if still is None:
                    await _assign(session, row, actor, None, None)
            _set_targets(row, load_options(target.options))
            await session.flush()
        return await _info(session, row)


async def set_tags(
    ticket_id: int, guild_id: int, actor: Actor, tags: Iterable[str]
) -> TicketInfo:
    clean = list(
        dict.fromkeys(" ".join(tag.split()).lower()[:30] for tag in tags if tag.strip())
    )
    if len(clean) > MAX_TAGS:
        raise SupportError(N_("A ticket can have 10 tags at most."))
    # They are for the team, so the thread does not have them.
    async with _change(ticket_id, guild_id, actor, closed=True, shown=False) as (
        session,
        row,
    ):
        if row.tags != clean:
            _event(session, row, actor, "tags", ", ".join(row.tags), ", ".join(clean))
            row.tags = clean
            await session.flush()
        return await _info(session, row)


async def add_participant(
    ticket_id: int, guild_id: int, actor: Actor, user_id: int, name: str
) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        count = await session.scalar(
            select(func.count()).where(Participant.ticket_id == ticket_id)
        )
        if (count or 0) >= MAX_PARTICIPANTS:
            raise SupportError(N_("There are too many people in this ticket."))
        added = await session.scalar(
            insert(Participant)
            .values(ticket_id=ticket_id, user_id=user_id, name=name[:100])
            .on_conflict_do_nothing()
            .returning(Participant.user_id)
        )
        if added is not None:
            _event(session, row, actor, "joined", None, name)
        await session.flush()
        return await _info(session, row)


async def remove_participant(
    ticket_id: int, guild_id: int, actor: Actor, user_id: int
) -> TicketInfo:
    async with _change(ticket_id, guild_id, actor) as (session, row):
        name = await session.scalar(
            delete(Participant)
            .where(Participant.ticket_id == ticket_id, Participant.user_id == user_id)
            .returning(Participant.name)
        )
        if name is None:
            raise SupportError(N_("That person was not added to this ticket."))
        _event(session, row, actor, "removed", name)
        await session.flush()
        return await _info(session, row)


# -- notes


def _note_text(content: str) -> str:
    content = content.strip()
    if not 0 < len(content) <= MAX_NOTE:
        raise SupportError(N_("Write a note of 4000 characters at most."))
    return content


async def add_note(
    ticket_id: int,
    guild_id: int,
    actor: Actor,
    content: str,
    *,
    action_id: int | None = None,
) -> None:
    async with _change(ticket_id, guild_id, actor, closed=True, shown=False) as (
        session,
        row,
    ):
        if action_id is not None:
            # At the same time, so that it cannot be written twice if the bot stops here.
            await session.execute(delete(Action).where(Action.id == action_id))
        session.add(
            Note(
                ticket_id=ticket_id,
                author_id=actor.id,
                author_name=actor.name[:100],
                content=_note_text(content),
            )
        )
        _event(session, row, actor, "note")


async def edit_note(
    ticket_id: int, guild_id: int, actor: Actor, note_id: int, content: str | None
) -> None:
    """Change a note, or delete it. Only its author and the managers can."""
    async with _change(ticket_id, guild_id, actor, closed=True, shown=False) as (
        session,
        row,
    ):
        note = await session.get(Note, note_id, with_for_update=True)
        if note is None or note.ticket_id != ticket_id:
            raise SupportError(N_("That note does not exist anymore."))
        if note.author_id != actor.id and not actor.manager:
            raise SupportError(N_("Only whoever wrote it can do this."))
        if content is None:
            await session.delete(note)
            _event(session, row, actor, "note_deleted")
        else:
            note.content, note.edited_at = _note_text(content), _now()


# -- messages


async def add_message(
    ticket_id: int, message: MessageInfo, *, agent: bool, web: bool = False
) -> TicketInfo | None:
    """Copy a message, and change the status depending on who has to answer now.

    Someone who is not the requester nor was added to the ticket is also from the team, as only a
    moderator could have entered. Returns the ticket if its status changed. The same message is never counted twice.
    """
    async with Database.acquire() as session:
        row = await _row(session, ticket_id)
        staff = message.author_id != row.requester_id and (
            agent
            or await session.get(Participant, (ticket_id, message.author_id)) is None
        )
        added = await session.scalar(
            insert(TicketMessage)
            .values(
                id=message.id,
                ticket_id=ticket_id,
                author_id=message.author_id,
                author_name=message.author_name[:100],
                staff=staff,
                web=web,
                content=message.content,
                attachments=message.attachments,
                created_at=message.created_at,
                edited_at=message.edited_at,
            )
            .on_conflict_do_nothing()
            .returning(TicketMessage.id)
        )
        if added is None:
            return None
        row.last_message_id = max(row.last_message_id or 0, message.id)
        row.active_at = max(row.active_at, message.created_at)
        before = row.status
        actor = Actor(message.author_id, message.author_name)
        if staff:
            row.first_response_at = row.first_response_at or message.created_at
            if row.status in (Status.OPEN, Status.IN_PROGRESS, Status.WAITING_SUPPORT):
                _set_status(session, row, actor, Status.WAITING_REQUESTER)
        elif row.status in (
            Status.IN_PROGRESS,
            Status.WAITING_REQUESTER,
            Status.RESOLVED,
        ):
            _set_status(session, row, actor, Status.WAITING_SUPPORT)
        if row.status == before:
            return None
        row.stale = True
        await session.flush()
        return await _info(session, row)


async def edit_message(message_id: int, content: str, edited_at: datetime) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(TicketMessage)
            .where(TicketMessage.id == message_id, TicketMessage.content != content)
            .values(content=content, edited_at=edited_at)
        )


async def delete_messages(message_ids: Collection[int]) -> None:
    async with Database.acquire() as session:
        await session.execute(
            delete(TicketMessage).where(TicketMessage.id.in_(message_ids))
        )


async def delete_missing(
    ticket_id: int, start: int, end: int, kept: Collection[int]
) -> None:
    """Forget the messages of a range that are not in Discord anymore."""
    async with Database.acquire() as session:
        await session.execute(
            delete(TicketMessage).where(
                TicketMessage.ticket_id == ticket_id,
                TicketMessage.id.between(start, end),
                TicketMessage.id.not_in(kept),
            )
        )
        await session.execute(
            update(Ticket)
            .where(
                Ticket.id == ticket_id, func.coalesce(Ticket.last_message_id, 0) < end
            )
            .values(last_message_id=end)
        )


async def web_message_author(ticket_id: int, message_id: int) -> int | None:
    """Who wrote a message in the dashboard, or ``None`` if it does not come from there."""
    async with Database.acquire() as session:
        return await session.scalar(
            select(TicketMessage.author_id).where(
                TicketMessage.id == message_id,
                TicketMessage.ticket_id == ticket_id,
                TicketMessage.web,
            )
        )


async def is_copied(message_id: int) -> bool:
    async with Database.acquire() as session:
        return await session.get(TicketMessage, message_id) is not None


# -- the threads


async def stale_tickets(off: Collection[int] = (), limit: int = 50) -> list[int]:
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Ticket.id)
            .where(
                Ticket.stale,
                Ticket.status != Status.CREATING,
                _is_on(Ticket.guild_id, off),
            )
            .order_by(Ticket.id)
            .limit(limit)
        )
        return list(rows)


async def update_ticket(ticket_id: int, **values: Any) -> None:
    """Save something about the thread, which does not change the state of the ticket."""
    async with Database.acquire() as session:
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id).values(**values)
        )


async def lost_threads(thread_id: int | None, channel_id: int | None = None) -> None:
    """A thread was deleted, or all the ones of a channel. The tickets stay."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Ticket)
            .where(
                Ticket.thread_id.is_not(None),
                Ticket.thread_id == thread_id
                if thread_id is not None
                else Ticket.channel_id == channel_id,
            )
            .with_for_update()
        )
        for row in rows:
            row.thread_id = row.header_id = row.last_message_id = None
            row.locked = row.stale = False
            _event(session, row, None, "thread_lost")


async def recovered(
    ticket_id: int,
    actor: Actor,
    channel_id: int,
    thread_id: int,
    header_id: int,
) -> TicketInfo:
    async with Database.acquire() as session:
        row = await _row(session, ticket_id)
        if row.thread_id is not None:
            raise SupportError(N_("This ticket already has a thread."))
        row.channel_id, row.thread_id = channel_id, thread_id
        row.header_id, row.problem = header_id, None
        _event(session, row, actor, "thread_recovered")
        await session.flush()
        return await _info(session, row)


# -- what the dashboard asks for


async def pending_actions(off: Collection[int] = ()) -> list[int]:
    """The tickets with something to do."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Action.ticket_id)
            .where(Action.status == "pending", _is_on(Action.guild_id, off))
            .distinct()
            .limit(200)
        )
        return list(rows)


async def next_action(ticket_id: int) -> ActionInfo | None:
    """The oldest action of a ticket. It is pending until it finishes, even if the bot stops."""
    async with Database.acquire() as session:
        row = await session.scalar(
            select(Action)
            .where(Action.status == "pending", Action.ticket_id == ticket_id)
            .order_by(Action.id)
            .limit(1)
            .with_for_update()
        )
        if row is None:
            return None
        row.attempts += 1
        return ActionInfo(
            row.id,
            row.guild_id,
            row.ticket_id,
            row.actor_id,
            row.kind,
            row.data,
            row.attempts,
            row.created_at,
        )


async def finish_action(action_id: int, error: str | None = None) -> None:
    async with Database.acquire() as session:
        if error is None:
            await session.execute(delete(Action).where(Action.id == action_id))
        else:
            # What was written is not kept, as the dashboard still has it.
            await session.execute(
                update(Action)
                .where(Action.id == action_id)
                .values(status="failed", error=error[:300], data={})
            )


# -- what happens by itself


async def overdue(
    off: Collection[int] = (),
) -> list[tuple[TicketInfo, str, bool]]:
    """Take the tickets that missed a target, only once for each one, and if that escalated them."""
    found = []
    now = _now()
    response = and_(
        Ticket.first_response_at.is_(None),
        Ticket.response_due <= now,
        ~Ticket.alerted.contains(["response"]),
    )
    resolution = and_(
        Ticket.paused_at.is_(None),
        Ticket.resolution_due <= now,
        ~Ticket.alerted.contains(["resolution"]),
    )
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Ticket, case((response, "response"), else_="resolution"))
            .where(
                Ticket.status.in_(ACTIVE),
                or_(response, resolution),
                _is_on(Ticket.guild_id, off),
            )
            .order_by(Ticket.id)
            .limit(20)
            .with_for_update(skip_locked=True)
        )
        for row, target in rows.all():
            row.alerted = [*row.alerted, target]
            _event(session, row, None, "overdue", None, target)
            options = await _options(session, row)
            escalated = (
                options is not None
                and options.escalate
                and row.status != Status.ESCALATED
            )
            if escalated:
                _set_status(session, row, None, Status.ESCALATED)
                row.stale = True
            await session.flush()
            found.append((await _info(session, row), target, escalated))
    return found


def _days(name: str, default: int) -> Any:
    """An option of the department in days, which is not saved if it is the default one."""
    return func.make_interval(
        0,
        0,
        0,
        func.coalesce(
            Department.options[name].astext.cast(Ticket.number.type), default
        ),
    )


async def inactive(off: Collection[int] = ()) -> list[tuple[int, int]]:
    """The tickets to close because the requester did not answer."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Ticket.id, Ticket.guild_id)
            .join(Department, Department.id == Ticket.department_id)
            .where(
                Ticket.status.in_((Status.WAITING_REQUESTER, Status.RESOLVED)),
                _is_on(Ticket.guild_id, off),
                func.coalesce(Department.options["auto_close_days"].astext, "3") != "0",
                Ticket.active_at
                < func.now() - _days("auto_close_days", Options().auto_close_days),
            )
            .limit(20)
        )
        return [(ticket_id, guild_id) for ticket_id, guild_id in rows]


async def erase(
    ticket_id: int, guild_id: int, actor: Actor | None = None
) -> TicketInfo:
    """Delete the copy of what was said in a ticket, and leave only its state and its history."""
    async with _change(ticket_id, guild_id, actor, closed=True, shown=False) as (
        session,
        row,
    ):
        if actor is not None and not actor.manager:
            raise SupportError(N_("You need the Manage Server permission to do this."))
        if row.status != Status.CLOSED:
            raise SupportError(N_("Close the ticket first."))
        before = await _info(session, row)
        if row.erased_at is None:
            for model in (TicketMessage, Note, Participant):
                await session.execute(delete(model).where(model.ticket_id == ticket_id))
            row.subject, row.answers, row.tags = "", [], []
            row.erased_at = _now()
            _event(session, row, actor, "erased")
        return before


async def expired() -> list[tuple[int, int]]:
    """The tickets whose conversation does not have to be kept anymore."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Ticket.id, Ticket.guild_id)
            .outerjoin(Department, Department.id == Ticket.department_id)
            .where(
                Ticket.status == Status.CLOSED,
                Ticket.erased_at.is_(None),
                Ticket.closed_at
                < func.now() - _days("retention_days", Options().retention_days),
            )
            .limit(100)
        )
        return [(ticket_id, guild_id) for ticket_id, guild_id in rows]


async def purge() -> None:
    """Delete what is not needed anymore."""
    now = _now()
    async with Database.acquire() as session:
        await session.execute(
            delete(Ticket).where(
                Ticket.erased_at.is_not(None), Ticket.closed_at < now - _KEPT
            )
        )
        await session.execute(
            delete(Action).where(
                Action.status == "failed", Action.created_at < now - timedelta(days=1)
            )
        )
