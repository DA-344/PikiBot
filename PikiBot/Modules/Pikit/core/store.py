"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Every query of Pikit. Proposals are never kept in memory: they are read when they are needed.
from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

from sqlalchemy import BigInteger, and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from .errors import PikitError
from .models import (
    Baseline,
    Guild,
    History,
    Notice,
    Proposal,
    Request,
    Review,
    Reviewer,
    Revision,
    Run,
    Settings,
    Snapshot,
    Step,
    Template,
)
from .operations import (
    MAX_BYTES,
    MAX_OPERATIONS,
    PLACE,
    SCHEMA,
    CreateOperation,
    MoveOperation,
    Operation,
    SetOperation,
    dump,
    opposite,
    parse,
    parse_one,
    resolve,
    to_json,
)
from .state import Place, from_key

MAX_OPEN = 25
MAX_REVISIONS = 50
_KEEP = timedelta(days=365)
MAX_REVIEWS = 200
MAX_ENTRIES = 200
"""How many changes from outside are saved each time."""
_SETTLED = timedelta(seconds=5)
"""Without edits for this long, the message of a proposal is updated."""
_KEEP_SNAPSHOT = timedelta(days=1)


class Status(StrEnum):
    DRAFT = "draft"
    REVIEW = "review"
    SCHEDULED = "scheduled"
    APPLYING = "applying"
    APPLIED = "applied"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def can_be_applied(self) -> bool:
        return Status.APPLYING in _NEXT[self]

    @property
    def can_be_scheduled(self) -> bool:
        return Status.SCHEDULED in _NEXT[self]


CLOSED = (Status.APPLIED, Status.PARTIAL, Status.CANCELLED)
"""The rest are open. The trigger that limits them and the dashboard have the same list."""

# The only place that says what can come after each status.
_NEXT = {
    Status.DRAFT: {
        Status.REVIEW,
        Status.SCHEDULED,
        Status.APPLYING,
        Status.CANCELLED,
    },
    Status.REVIEW: {
        Status.DRAFT,
        Status.SCHEDULED,
        Status.APPLYING,
        Status.CANCELLED,
    },
    Status.FAILED: {
        Status.REVIEW,
        Status.SCHEDULED,
        Status.APPLYING,
        Status.CANCELLED,
    },
    # Without its schedule, it goes back to what it was.
    Status.SCHEDULED: {
        Status.DRAFT,
        Status.REVIEW,
        Status.APPLYING,
        Status.FAILED,
        Status.CANCELLED,
    },
    Status.PARTIAL: {Status.APPLYING},
    Status.APPLYING: {Status.APPLIED, Status.PARTIAL, Status.FAILED},
    Status.APPLIED: set(),
    Status.CANCELLED: set(),
}


class LockLost(Exception):
    """Another process is in charge of the server now."""


@dataclass(frozen=True, slots=True)
class RequestInfo:
    id: int
    guild_id: int
    proposal_id: int | None
    actor_id: int
    kind: str
    edit: int | None
    attempts: int
    confirmed: bool = False
    data: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ProposalInfo:
    id: int
    guild_id: int
    number: int
    title: str
    status: Status
    author_id: int
    author_name: str
    schema: int
    operations: list[Any]
    edit: int
    names: dict[str, Any]
    """How everything that it mentions was called the last time that it was compared."""
    undoes_id: int | None
    created_at: datetime
    updated_at: datetime
    plan: dict[str, Any] | None = None
    scheduled_at: datetime | None = None
    scheduled_by: str = ""

    def read(self) -> list[Operation]:
        return parse(self.operations, self.schema)

    def mentions(self) -> set[int]:
        """The IDs of everything that its changes are about."""
        found: set[int] = set()
        try:
            for item in self.read():
                found |= {item.target, *item.mentions()}
        except PikitError:
            pass
        return found

    @property
    def risks(self) -> set[str]:
        """Why its changes deserve a second look, as they were compared the last time."""
        return {
            item["risk"]
            for item in (self.plan or {}).get("operations", {}).values()
            if item.get("risk")
        }


@dataclass(frozen=True, slots=True)
class ScheduleInfo:
    """A proposal that is waiting for its time, with who has to be able to apply it then."""

    guild_id: int
    proposal_id: int
    edit: int
    at: datetime
    actor_id: int
    actor_name: str
    confirmed: bool
    bypass: bool


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    name: str
    schema: int
    operations: list[Any]
    names: dict[str, Any]

    def read(self) -> list[Operation]:
        return parse(self.operations, self.schema)


@dataclass(frozen=True, slots=True)
class StepInfo:
    position: int
    operation: Operation
    status: str
    error: str | None
    before: Any
    result: Any

    @property
    def is_left(self) -> bool:
        return self.status in ("pending", "running")


@dataclass(frozen=True, slots=True)
class RunInfo:
    id: int
    guild_id: int
    proposal_id: int
    number: int
    actor_id: int
    actor_name: str
    started_at: datetime
    steps: list[StepInfo]


@dataclass(frozen=True, slots=True)
class HistoryInfo:
    number: int | None
    actor_name: str
    is_ours: bool
    type: str
    target_id: int
    path: str
    before: Any
    after: Any
    names: dict[str, Any]
    created_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


def _proposal(row: Proposal) -> ProposalInfo:
    return ProposalInfo(
        row.id,
        row.guild_id,
        row.number,
        row.title,
        Status(row.status),
        row.author_id,
        row.author_name,
        row.schema,
        row.operations,
        row.edit,
        (row.plan or {}).get("names", {}),
        row.undoes_id,
        row.created_at,
        row.updated_at,
        row.plan,
        row.scheduled_at,
        (row.schedule or {}).get("name", ""),
    )


def _move(row: Proposal, status: Status) -> None:
    """Change the status of a proposal, whose row is locked."""
    if status not in _NEXT[Status(row.status)]:
        raise PikitError("status")
    if status is not Status.SCHEDULED:
        row.scheduled_at = row.schedule = None
    row.status = status
    row.updated_at = _now()


async def _locked_proposal(
    session: AsyncSession, guild_id: int, proposal_id: int | None
) -> Proposal:
    row = await session.scalar(
        select(Proposal)
        .where(Proposal.id == proposal_id, Proposal.guild_id == guild_id)
        .with_for_update()
    )
    if row is None:
        raise PikitError("missing")
    return row


# -- the lock of a server


async def lock(guild_id: int, token: str, seconds: int) -> bool:
    """Take the lock of a server, if nobody has it or if it expired."""
    until = func.now() + timedelta(seconds=seconds)
    statement = insert(Guild).values(id=guild_id, lock_token=token, lock_until=until)
    async with Database.acquire() as session:
        found = await session.scalar(
            statement.on_conflict_do_update(
                index_elements=[Guild.id],
                set_={"lock_token": token, "lock_until": until},
                where=or_(Guild.lock_until.is_(None), Guild.lock_until < func.now()),
            ).returning(Guild.id)
        )
    return found is not None


async def _renew(
    session: AsyncSession, guild_id: int, token: str, seconds: int
) -> None:
    found = await session.scalar(
        update(Guild)
        .where(
            Guild.id == guild_id,
            Guild.lock_token == token,
            Guild.lock_until > func.now(),
        )
        .values(lock_until=func.now() + timedelta(seconds=seconds))
        .returning(Guild.id)
    )
    if found is None:
        raise LockLost


async def unlock(guild_id: int, token: str) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Guild)
            .where(Guild.id == guild_id, Guild.lock_token == token)
            .values(lock_token=None, lock_until=None)
        )


# -- what the dashboard asks for


async def waiting_guilds(off: Collection[int] = ()) -> list[int]:
    """The servers with something to answer."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Request.guild_id)
            .where(Request.status == "pending", Request.guild_id.not_in(off))
            .distinct()
        )
        return [*rows]


async def next_request(guild_id: int) -> RequestInfo | None:
    async with Database.acquire() as session:
        row = await session.scalar(
            select(Request)
            .where(Request.status == "pending", Request.guild_id == guild_id)
            .order_by(Request.id)
            .limit(1)
        )
        if row is None:
            return None
        return RequestInfo(
            row.id,
            row.guild_id,
            row.proposal_id,
            row.actor_id,
            row.kind,
            row.edit,
            row.attempts,
            row.confirmed,
            row.data,
        )


async def count_attempt(request_id: int) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Request)
            .where(Request.id == request_id)
            .values(attempts=Request.attempts + 1)
        )


async def finish_request(request_id: int, error: str | None = None) -> None:
    async with Database.acquire() as session:
        if error is None:
            await session.execute(delete(Request).where(Request.id == request_id))
        else:
            await session.execute(
                update(Request)
                .where(Request.id == request_id)
                .values(status="failed", error=error)
            )


# -- the server and the plan


async def save_snapshot(guild_id: int, data: dict[str, Any]) -> None:
    values = {"schema": SCHEMA, "data": data, "taken_at": _now()}
    async with Database.acquire() as session:
        await session.execute(
            insert(Snapshot)
            .values(guild_id=guild_id, **values)
            .on_conflict_do_update(index_elements=[Snapshot.guild_id], set_=values)
        )


async def save_plan(proposal_id: int, edit: int, plan: dict[str, Any]) -> None:
    """Save how a proposal compares with the server, unless it was edited in the meantime."""
    async with Database.acquire() as session:
        await session.execute(
            update(Proposal)
            .where(Proposal.id == proposal_id, Proposal.edit == edit)
            .values(plan={**plan, "edit": edit})
        )


# -- proposals


async def proposal(guild_id: int, proposal_id: int | None) -> ProposalInfo:
    async with Database.acquire() as session:
        row = await session.scalar(
            select(Proposal).where(
                Proposal.id == proposal_id, Proposal.guild_id == guild_id
            )
        )
        if row is None:
            raise PikitError("missing")
        return _proposal(row)


async def by_number(guild_id: int, number: int) -> ProposalInfo:
    async with Database.acquire() as session:
        row = await session.scalar(
            select(Proposal).where(
                Proposal.number == number, Proposal.guild_id == guild_id
            )
        )
        if row is None:
            raise PikitError("missing")
        return _proposal(row)


async def open_proposals(guild_id: int) -> list[ProposalInfo]:
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Proposal)
            .where(Proposal.guild_id == guild_id, Proposal.status.not_in(CLOSED))
            .order_by(Proposal.number.desc())
            .limit(MAX_OPEN)
        )
        return [_proposal(row) for row in rows]


async def history(guild_id: int, limit: int) -> list[HistoryInfo]:
    async with Database.acquire() as session:
        rows = await session.execute(
            select(History, Proposal.number)
            .outerjoin(Proposal, Proposal.id == History.proposal_id)
            .where(History.guild_id == guild_id)
            .order_by(History.id.desc())
            .limit(limit)
        )
        return [
            HistoryInfo(
                number,
                row.actor_name,
                row.is_ours,
                row.type,
                row.target_id,
                row.path,
                row.before,
                row.after,
                row.names,
                row.created_at,
            )
            for row, number in rows
        ]


def read_place(value: dict[str, Any]) -> Place:
    """A place, as it is saved."""
    parent, after = (
        None if value[key] is None else from_key(value[key])
        for key in ("parent", "after")
    )
    return Place(parent, after)


def _saved(operation: Operation, value: Any, default: Any) -> Any:
    """A value that was saved with a step, or the one of the operation if it was not."""
    if value is None:
        return default
    if isinstance(operation, MoveOperation):
        return read_place(value)
    return value


async def move(request: RequestInfo, status: Status) -> None:
    """Close a proposal, ask for its review or make it a draft again."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, request.guild_id, request.proposal_id)
        if status is Status.REVIEW:
            if row.edit != request.edit:
                raise PikitError("edited")
            if not row.operations:
                raise PikitError("empty")
            await _revision(session, row)
        _move(row, status)
        await session.execute(delete(Request).where(Request.id == request.id))


# -- applying it later


async def schedule(
    request: RequestInfo, actor_name: str, at: datetime, *, bypass: bool
) -> None:
    """Save when to apply a proposal, and who does it."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, request.guild_id, request.proposal_id)
        if row.edit != request.edit:
            raise PikitError("edited")
        await _revision(session, row)
        before = row.status
        _move(row, Status.SCHEDULED)
        row.scheduled_at = at
        row.schedule = {
            "by": str(request.actor_id),
            "name": actor_name,
            "from": before,
            "confirmed": request.confirmed,
            "bypass": bypass,
        }
        await session.execute(delete(Request).where(Request.id == request.id))


async def unschedule(request: RequestInfo) -> None:
    """Leave a proposal like it was before scheduling it."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, request.guild_id, request.proposal_id)
        if row.status != Status.SCHEDULED:
            raise PikitError("status")
        _move(row, Status((row.schedule or {}).get("from", Status.DRAFT)))
        await session.execute(delete(Request).where(Request.id == request.id))


async def scheduled(seconds: float) -> list[ScheduleInfo]:
    """What has to be applied in the next seconds, or should have been already."""
    async with Database.acquire() as session:
        rows = await session.scalars(
            select(Proposal)
            .where(
                Proposal.status == Status.SCHEDULED,
                Proposal.scheduled_at < _now() + timedelta(seconds=seconds),
            )
            .order_by(Proposal.scheduled_at)
            .limit(100)
        )
        return [
            ScheduleInfo(
                row.guild_id,
                row.id,
                row.edit,
                row.scheduled_at,
                int(row.schedule["by"]),
                row.schedule["name"],
                row.schedule["confirmed"],
                row.schedule["bypass"],
            )
            for row in rows
            if row.scheduled_at is not None and row.schedule is not None
        ]


async def fail_scheduled(item: ScheduleInfo, error: str) -> None:
    """Save why something could not be applied at its time. Nothing was changed."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, item.guild_id, item.proposal_id)
        if row.status != Status.SCHEDULED or row.scheduled_at != item.at:
            return  # someone changed it at the last moment
        _move(row, Status.FAILED)
        revision = await _revision(session, row)
        session.add(
            Run(
                guild_id=row.guild_id,
                proposal_id=row.id,
                revision_id=revision.id,
                actor_id=item.actor_id,
                actor_name=item.actor_name,
                bypassed=item.bypass,
                status=Status.FAILED,
                error=error,
                finished_at=_now(),
            )
        )


# -- using the changes again


async def template(guild_id: int, template_id: Any) -> TemplateInfo:
    if type(template_id) is not int or not 0 < template_id < 2**63:
        raise PikitError("invalid")
    async with Database.acquire() as session:
        row = await session.scalar(
            select(Template).where(
                Template.id == template_id, Template.guild_id == guild_id
            )
        )
        if row is None:
            raise PikitError("no_template")
        return TemplateInfo(row.name, row.schema, row.operations, row.names)


async def propose(
    request: RequestInfo,
    actor_name: str,
    title: str,
    operations: list[Operation],
    names: dict[str, Any],
) -> None:
    """Create a draft with some changes, and finish the request with it."""
    async with Database.acquire() as session:
        await session.execute(delete(Request).where(Request.id == request.id))
        await _propose(
            session, request, actor_name, operations, title=title, names=names
        )


def _is_extra(operations: Sequence[Operation]) -> bool:
    """Whether the last change gives a role that is created again its permissions in a channel."""
    last = operations[-1]
    made = {item.target for item in operations if isinstance(item, CreateOperation)}
    return (
        isinstance(last, SetOperation)
        and last.target > 0
        and (last.subject or 0) in made
    )


async def undo(request: RequestInfo, actor_name: str) -> None:
    """Create the proposal with the opposite changes, or do nothing if there is already an open one."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, request.guild_id, request.proposal_id)
        if row.status not in (Status.APPLIED, Status.PARTIAL):
            raise PikitError("status")
        await session.execute(delete(Request).where(Request.id == request.id))
        if await session.scalar(
            select(Proposal.id)
            .where(Proposal.undoes_id == row.id, Proposal.status.not_in(CLOSED))
            .limit(1)
        ):
            return
        steps = await session.scalars(
            select(Step)
            .join(Run, Run.id == Step.run_id)
            .where(Run.proposal_id == row.id, Step.status == "done")
            .order_by(Step.run_id, Step.position)
        )
        ids = await _created(session, row.id)
        changes = []
        for step in steps:
            item = resolve(parse_one(step.operation), ids)
            before = _saved(item, step.before, item.before)
            after = _saved(item, step.result, item.after)
            changes.append((item.type, item.target, item.path, before, after))
        await _propose(session, request, actor_name, opposite(changes), row.id)


async def _propose(
    session: AsyncSession,
    request: RequestInfo,
    actor_name: str,
    operations: list[Operation],
    undoes_id: int | None = None,
    *,
    title: str = "",
    names: dict[str, Any] | None = None,
) -> None:
    """Create a proposal with some changes, for example the ones that undo something."""
    if not operations:
        raise PikitError("empty")
    # What a role had in the channels goes at the end, and it is what can be too much.
    while len(operations) > MAX_OPERATIONS and _is_extra(operations):
        operations.pop()
    data = dump(operations)
    if len(data) > MAX_OPERATIONS or len(json.dumps(data)) > MAX_BYTES:
        raise PikitError("too_big")
    opened = await session.scalar(
        select(func.count())
        .select_from(Proposal)
        .where(Proposal.guild_id == request.guild_id, Proposal.status.not_in(CLOSED))
    )
    if (opened or 0) >= MAX_OPEN:
        raise PikitError("too_many")
    # Without a title, the dashboard writes it in each language.
    session.add(
        Proposal(
            guild_id=request.guild_id,
            author_id=request.actor_id,
            author_name=actor_name,
            title=title,
            operations=data,
            undoes_id=undoes_id,
            # Until it is compared, to know how what does not exist was called.
            plan=names and {"edit": 0, "operations": {}, "names": names},
        )
    )


async def restore(request: RequestInfo, actor_name: str) -> None:
    """Create a proposal that undoes a part of the history.

    It can be everything that changed together, or everything after one of the changes.
    """
    data = request.data or {}
    batch, after, until = (data.get(key) for key in ("batch", "after", "until"))
    statement = select(History).where(History.guild_id == request.guild_id)
    if isinstance(batch, str):
        statement = statement.where(History.batch == batch)
    elif isinstance(after, int) and (until is None or isinstance(until, int)):
        statement = statement.where(History.id > after)
        if until is not None:
            statement = statement.where(History.id <= until)
    else:
        raise PikitError("invalid")
    async with Database.acquire() as session:
        rows = [*await session.scalars(statement.order_by(History.id).limit(1001))]
        if len(rows) > 1000:
            raise PikitError("too_big")
        changes = []
        for row in rows:
            before, after = row.before, row.after
            if row.path == "icon" and "image" in (before, after):
                continue  # nobody has the image
            if row.path == PLACE:
                before, after = read_place(before), read_place(after)
            changes.append((row.type, row.target_id, row.path, before, after))
        await session.execute(delete(Request).where(Request.id == request.id))
        await _propose(session, request, actor_name, opposite(changes))


# -- reviews


@dataclass(frozen=True, slots=True)
class SettingsInfo:
    approvals: int = 0
    reviewer_roles: frozenset[int] = frozenset()
    own_approval: bool = False
    sensitive: bool = False
    channel_id: int | None = None
    history: bool = True


async def settings(guild_id: int) -> SettingsInfo:
    async with Database.acquire() as session:
        row = await session.get(Settings, guild_id)
        if row is None:
            return SettingsInfo()
        return SettingsInfo(
            row.approvals,
            frozenset(row.reviewer_roles),
            row.own_approval,
            row.sensitive,
            row.channel_id,
            row.history,
        )


async def _revision(session: AsyncSession, row: Proposal) -> Revision:
    """The version with the changes that a proposal has now. It is created if it is new."""
    found = await session.scalar(
        select(Revision)
        .where(Revision.proposal_id == row.id)
        .order_by(Revision.number.desc())
        .limit(1)
    )
    if found is not None and found.operations == row.operations:
        return found
    number = 1 if found is None else found.number + 1
    if number > MAX_REVISIONS:
        raise PikitError("too_many_versions")
    found = Revision(
        guild_id=row.guild_id,
        proposal_id=row.id,
        number=number,
        author_id=row.author_id,
        operations=row.operations,
    )
    session.add(found)
    await session.flush()
    return found


async def add_review(
    request: RequestInfo, user_name: str, verdict: str, text: str
) -> None:
    """Save what someone thinks of the version that they were looking at."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, request.guild_id, request.proposal_id)
        if row.status != Status.REVIEW:
            raise PikitError("status")
        if row.edit != request.edit:
            raise PikitError("edited")
        written = await session.scalar(
            select(func.count()).select_from(Review).where(Review.proposal_id == row.id)
        )
        if (written or 0) >= MAX_REVIEWS:
            raise PikitError("too_many_versions")
        revision = await _revision(session, row)
        session.add(
            Review(
                guild_id=row.guild_id,
                proposal_id=row.id,
                revision_id=revision.id,
                user_id=request.actor_id,
                user_name=user_name,
                verdict=verdict,
                text=text,
            )
        )
        row.updated_at = _now()
        await session.execute(delete(Request).where(Request.id == request.id))


async def verdicts(proposal: ProposalInfo) -> dict[int, str]:
    """The last thing that each one said about the changes that a proposal has now.

    What was said about any other version does not count.
    """
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Review.user_id, Review.verdict)
            .join(Revision, Revision.id == Review.revision_id)
            .join(Proposal, Proposal.id == Review.proposal_id)
            .where(
                Review.proposal_id == proposal.id,
                Proposal.edit == proposal.edit,
                Revision.operations == Proposal.operations,
            )
            .order_by(Review.id)
        )
        return {row.user_id: row.verdict for row in rows}


async def publish_reviewer(guild_id: int, user_id: int, can_review: bool) -> None:
    values = {"can_review": can_review, "checked_at": _now()}
    async with Database.acquire() as session:
        await session.execute(
            insert(Reviewer)
            .values(guild_id=guild_id, user_id=user_id, **values)
            .on_conflict_do_update(
                index_elements=[Reviewer.guild_id, Reviewer.user_id], set_=values
            )
        )


# -- the messages in Discord


@dataclass(frozen=True, slots=True)
class NoticeInfo:
    proposal_id: int
    guild_id: int
    channel_id: int
    message_id: int | None
    shown: str
    """What the message has to say now."""


async def notices(off: Collection[int] = ()) -> list[NoticeInfo]:
    """The messages that have to be sent or edited."""
    reviews = (
        select(func.count())
        .select_from(Review)
        .where(Review.proposal_id == Proposal.id)
        .scalar_subquery()
    )
    shown = func.concat_ws(
        ":",
        Proposal.status,
        Proposal.edit,
        reviews,
        Proposal.plan["problem"].astext,
        func.extract("epoch", Proposal.scheduled_at).cast(BigInteger),
    )
    async with Database.acquire() as session:
        rows = await session.execute(
            select(
                Proposal.id,
                Proposal.guild_id,
                func.coalesce(Notice.channel_id, Settings.channel_id).label("channel"),
                Notice.message_id,
                shown.label("shown"),
            )
            .outerjoin(Notice, Notice.proposal_id == Proposal.id)
            .outerjoin(Settings, Settings.guild_id == Proposal.guild_id)
            .where(
                Proposal.guild_id.not_in(off),
                Proposal.updated_at < _now() - _SETTLED,
                or_(
                    and_(Notice.message_id.is_not(None), Notice.shown != shown),
                    and_(
                        Notice.proposal_id.is_(None),
                        Settings.channel_id.is_not(None),
                        # Not the ones from before choosing the channel.
                        Proposal.updated_at > Settings.updated_at,
                        Proposal.status.in_(
                            (
                                Status.REVIEW,
                                Status.SCHEDULED,
                                Status.APPLIED,
                                Status.PARTIAL,
                            )
                        ),
                    ),
                ),
            )
            .order_by(Proposal.id)
            .limit(50)
        )
        return [
            NoticeInfo(row.id, row.guild_id, row.channel, row.message_id, row.shown)
            for row in rows
        ]


async def next_notice() -> float:
    """In how many seconds there could be a message to update."""
    async with Database.acquire() as session:
        last = await session.scalar(
            select(func.max(Proposal.updated_at)).where(
                Proposal.updated_at > _now() - _SETTLED
            )
        )
        if last is None:
            return 60
        return max((last + _SETTLED - _now()).total_seconds(), 0) + 0.5


async def save_notice(notice: NoticeInfo, message_id: int | None) -> None:
    values = {"message_id": message_id, "shown": notice.shown}
    async with Database.acquire() as session:
        await session.execute(
            insert(Notice)
            .values(
                proposal_id=notice.proposal_id, channel_id=notice.channel_id, **values
            )
            .on_conflict_do_update(index_elements=[Notice.proposal_id], set_=values)
        )


# -- changes from outside


async def baseline(guild_id: int) -> dict[str, Any] | None:
    """How the server was the last time that its changes were looked at."""
    async with Database.acquire() as session:
        return await session.scalar(
            select(Baseline.data).where(Baseline.guild_id == guild_id)
        )


async def save_baseline(
    guild_id: int, data: dict[str, Any], entries: Sequence[dict[str, Any]] = ()
) -> None:
    """Save how the server is, and what had changed since the last time, all together."""
    values = {"data": data, "taken_at": _now()}
    batch = uuid4().hex
    async with Database.acquire() as session:
        await session.execute(
            insert(Baseline)
            .values(guild_id=guild_id, **values)
            .on_conflict_do_update(index_elements=[Baseline.guild_id], set_=values)
        )
        if entries:
            await session.execute(
                insert(History),
                [
                    {
                        "guild_id": guild_id,
                        "is_ours": False,
                        "batch": batch,
                        **entry,
                    }
                    for entry in entries[:MAX_ENTRIES]
                ],
            )


async def forget_baseline(guild_id: int) -> None:
    async with Database.acquire() as session:
        await session.execute(delete(Baseline).where(Baseline.guild_id == guild_id))


async def baseline_with_changes(
    guild_id: int,
) -> tuple[dict[str, Any], set[tuple[str, int, str]]] | None:
    """How the server was, and what Pikit has changed since then."""
    async with Database.acquire() as session:
        found = await session.get(Baseline, guild_id)
        if found is None:
            return None
        rows = await session.execute(
            select(History.type, History.target_id, History.path).where(
                History.guild_id == guild_id,
                History.is_ours,
                History.created_at >= found.taken_at,
            )
        )
        return found.data, {(row.type, row.target_id, row.path) for row in rows}


# -- applying


async def is_running(guild_id: int) -> bool:
    async with Database.acquire() as session:
        return bool(
            await session.scalar(
                select(
                    exists().where(Run.guild_id == guild_id, Run.status == "running")
                )
            )
        )


async def start_run(
    request: RequestInfo,
    operations: Sequence[Operation],
    actor_name: str,
    created: Mapping[str, Any] | None = None,
    *,
    bypassed: bool = False,
) -> None:
    """Save the version and everything that has to be done, and finish the request with it.

    ``created`` has what an earlier attempt created, by the ID of the operation.
    From here, a restart does not lose or repeat anything.
    """
    data = dump(operations)
    created = created or {}
    try:
        async with Database.acquire() as session:
            row = await _locked_proposal(session, request.guild_id, request.proposal_id)
            if row.edit != request.edit:
                raise PikitError("edited")
            _move(row, Status.APPLYING)
            revision = await _revision(session, row)
            run = Run(
                guild_id=row.guild_id,
                proposal_id=row.id,
                revision_id=revision.id,
                actor_id=request.actor_id,
                actor_name=actor_name,
                bypassed=bypassed,
            )
            session.add(run)
            await session.flush()
            session.add_all(
                Step(
                    run_id=run.id,
                    position=position,
                    guild_id=row.guild_id,
                    operation=item,
                    status="skipped" if item["id"] in created else "pending",
                    result=created.get(item["id"]),
                )
                for position, item in enumerate(data, 1)
            )
            await session.execute(delete(Request).where(Request.id == request.id))
    except IntegrityError as error:
        if "pikit_run_running" in str(error.orig):
            raise PikitError("busy") from None
        raise


async def _created(
    session: AsyncSession, proposal_id: int, run_id: int | None = None
) -> dict[int, int]:
    """What has been created for a proposal: the real IDs, by the temporary ones."""
    statement = (
        select(Step.operation["target"].astext, Step.result["id"].astext)
        .join(Run, Run.id == Step.run_id)
        .where(
            Run.proposal_id == proposal_id,
            Step.operation["action"].astext == "create",
            Step.status.in_(("done", "skipped")),
        )
        .order_by(Step.run_id)
    )
    if run_id is not None:
        statement = statement.where(Step.run_id == run_id)
    rows = await session.execute(statement)
    return {from_key(old): int(new) for old, new in rows if new is not None}


async def created(proposal_id: int) -> dict[int, int]:
    async with Database.acquire() as session:
        return await _created(session, proposal_id)


async def unknown_creations(proposal_id: int) -> list[tuple[RunInfo, StepInfo]]:
    """What nobody knows if it was created, in the attempts of a proposal."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Run, Proposal.number, Step)
            .join(Proposal, Proposal.id == Run.proposal_id)
            .join(Step, Step.run_id == Run.id)
            .where(
                Run.proposal_id == proposal_id,
                Step.status == "unknown",
                Step.operation["action"].astext == "create",
            )
            .order_by(Step.run_id, Step.position)
        )
        return [
            (
                RunInfo(
                    run.id,
                    run.guild_id,
                    run.proposal_id,
                    number,
                    run.actor_id,
                    run.actor_name,
                    run.started_at,
                    [],
                ),
                StepInfo(
                    step.position,
                    parse_one(step.operation),
                    step.status,
                    step.error,
                    step.before,
                    step.result,
                ),
            )
            for run, number, step in rows
        ]


async def adopt(
    run: RunInfo, step: StepInfo, result: Any, names: dict[str, Any]
) -> None:
    """Save that something was created after all."""
    async with Database.acquire() as session:
        await session.execute(
            update(Step)
            .where(
                Step.run_id == run.id,
                Step.position == step.position,
                Step.status == "unknown",
            )
            .values(status="running", error=None)
        )
        await _finish_step(session, run, step, result, names)


async def running() -> list[tuple[int, int, datetime | None]]:
    """What is being applied, with the server and when to go on."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(Run.id, Run.guild_id, Run.retry_at).where(Run.status == "running")
        )
        return [(row.id, row.guild_id, row.retry_at) for row in rows]


async def load_run(run_id: int) -> RunInfo | None:
    async with Database.acquire() as session:
        found = (
            await session.execute(
                select(Run, Proposal.number)
                .join(Proposal, Proposal.id == Run.proposal_id)
                .where(Run.id == run_id, Run.status == "running")
            )
        ).first()
        if found is None:
            return None
        run, number = found
        steps = await session.scalars(
            select(Step).where(Step.run_id == run_id).order_by(Step.position)
        )
        ids = await _created(session, run.proposal_id, run_id)
        return RunInfo(
            run.id,
            run.guild_id,
            run.proposal_id,
            number,
            run.actor_id,
            run.actor_name,
            run.started_at,
            [
                StepInfo(
                    step.position,
                    resolve(parse_one(step.operation), ids),
                    step.status,
                    step.error,
                    step.before,
                    step.result,
                )
                for step in steps
            ],
        )


async def start_steps(
    run: RunInfo, steps: Sequence[tuple[StepInfo, Any]], token: str, seconds: int
) -> None:
    """Save that some changes are about to be asked for, with what there is now.

    The lock is renewed in the same transaction.
    """
    async with Database.acquire() as session:
        await _renew(session, run.guild_id, token, seconds)
        for step, before in steps:
            # If it was asked for already, what there was before is what was saved then.
            await session.execute(
                update(Step)
                .where(
                    Step.run_id == run.id,
                    Step.position == step.position,
                    Step.status == "pending",
                )
                .values(status="running", before=to_json(before))
            )
        await session.execute(update(Run).where(Run.id == run.id).values(retry_at=None))


async def finish_steps(
    run: RunInfo, steps: Sequence[tuple[StepInfo, Any]], names: dict[str, Any]
) -> None:
    """Save the changes that are in Discord, and add them to the history. Only the first time counts.

    The ones that were never asked for are skipped, as someone else did them.
    """
    async with Database.acquire() as session:
        for step, result in steps:
            await _finish_step(session, run, step, to_json(result), names)


async def _finish_step(
    session: AsyncSession,
    run: RunInfo,
    step: StepInfo,
    result: Any,
    names: dict[str, Any],
) -> None:
    done = (
        await session.execute(
            update(Step)
            .where(
                Step.run_id == run.id,
                Step.position == step.position,
                Step.status == "running",
            )
            .values(status="done", result=result)
            .returning(Step.before)
        )
    ).first()
    if done is None:
        await session.execute(
            update(Step)
            .where(
                Step.run_id == run.id,
                Step.position == step.position,
                Step.status == "pending",
            )
            .values(status="skipped", result=result)
        )
        return
    session.add(
        History(
            guild_id=run.guild_id,
            proposal_id=run.proposal_id,
            actor_id=run.actor_id,
            actor_name=run.actor_name,
            batch=f"run{run.id}",
            type=step.operation.type,
            target_id=step.operation.target,
            path=step.operation.path,
            before=to_json(step.operation.before)
            if done.before is None
            else done.before,
            after=result,
            names=names,
        )
    )


async def mark_step(
    run: RunInfo, position: int, error: str, status: str | None = None
) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Step)
            .where(Step.run_id == run.id, Step.position == position)
            .values(error=error, **({} if status is None else {"status": status}))
        )


async def postpone(run_id: int, seconds: float) -> None:
    async with Database.acquire() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id, Run.status == "running")
            .values(retry_at=_now() + timedelta(seconds=seconds))
        )


async def finish_run(run: RunInfo, error: str | None = None) -> None:
    """Save the result. It is never said that everything was applied if a part was not."""
    async with Database.acquire() as session:
        row = await _locked_proposal(session, run.guild_id, run.proposal_id)
        saved = await session.scalar(
            select(Run)
            .where(Run.id == run.id, Run.status == "running")
            .with_for_update()
        )
        if saved is None:
            return
        # Nobody knows if Discord did the ones that were asked for and not answered.
        await session.execute(
            update(Step)
            .where(Step.run_id == run.id, Step.status == "running")
            .values(status="unknown")
        )
        status = Status.APPLIED
        if error is not None:
            # An earlier attempt could have changed something too.
            changed = await session.scalar(
                select(
                    exists().where(
                        and_(
                            Step.run_id == Run.id,
                            Run.proposal_id == run.proposal_id,
                            Step.status.in_(("done", "unknown")),
                        )
                    )
                )
            )
            status = Status.PARTIAL if changed else Status.FAILED
        _move(row, status)
        saved.status, saved.error = status, error
        saved.retry_at, saved.finished_at = None, _now()


# -- cleaning


async def purge() -> None:
    """Delete what is not used anymore."""
    now = _now()
    async with Database.acquire() as session:
        for statement in (
            delete(Snapshot).where(Snapshot.taken_at < now - _KEEP_SNAPSHOT),
            delete(Request).where(
                Request.status == "failed", Request.created_at < now - _KEEP_SNAPSHOT
            ),
            delete(Proposal).where(
                Proposal.status.in_(CLOSED), Proposal.updated_at < now - _KEEP
            ),
            delete(History).where(History.created_at < now - _KEEP),
            delete(History).where(
                History.guild_id == Settings.guild_id,
                History.created_at
                < func.now() - func.make_interval(0, 0, 0, Settings.keep_days),
            ),
            delete(Reviewer).where(Reviewer.checked_at < now - _KEEP_SNAPSHOT),
        ):
            await session.execute(statement)
