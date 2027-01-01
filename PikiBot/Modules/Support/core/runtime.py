"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AbstractContextManager, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

import rcrd

from PikiBot.API import AutomationMember, Database, DatabaseEvent

from . import store, views
from .errors import SupportError
from .i18n import N_
from .options import Notice, Priority
from .store import (
    ActionInfo,
    Actor,
    DepartmentInfo,
    MessageInfo,
    PanelInfo,
    Status,
    TicketInfo,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Hashable, Iterable

    from PikiBot.API import AutomationEvent, AutomationSignal, Bot

_log = logging.getLogger(__name__)

_IDLE = 60
_TICK = 60
_RETRY = 30
_WORKERS = 8
"""Tickets that are worked on at the same time, so that a busy server does not stop the others."""
_ARCHIVE_AFTER = 10080
"""Minutes until Discord hides a thread where nobody writes. It does not close the ticket."""
_MAX_INVITED = 25
_MAX_AGENTS = 500
_CATCH_UP = 100
_UNFINISHED = timedelta(minutes=5)
_DISCORD_EPOCH = 1420070400000

_P = rcrd.Permissions
_NEEDED = {
    _P.VIEW_CHANNEL: N_("View Channel"),
    _P.READ_MESSAGE_HISTORY: N_("Read Message History"),
    _P.CREATE_PRIVATE_THREADS: N_("Create Private Threads"),
    _P.SEND_MESSAGES_IN_THREADS: N_("Send Messages in Threads"),
    _P.MANAGE_THREADS: N_("Manage Threads"),
}
# What Discord answers when something does not exist, or cannot be changed.
_UNKNOWN_CHANNEL = 10003
_UNKNOWN_MESSAGE = 10008
_ARCHIVED = 50083


def _explain(error: rcrd.HTTPException) -> str | None:
    """Explain an error that will not solve itself. It is in English, as it can be saved."""
    match error.status:
        case 403:
            return N_(
                "Discord does not let me do it. Check my permissions in the channel of the department."
            )
        case 404:
            return N_("It does not exist in Discord anymore.")
        case 400:
            return N_("Discord did not accept it.")
    return None


def _message(http: Any, channel_id: int, message_id: int) -> rcrd.Message:
    """Build a message that can be edited without having to fetch it."""
    return rcrd.Message.from_dict(
        {
            "id": str(message_id),
            "channel_id": str(channel_id),
            "author": {"id": "0", "username": "", "discriminator": "0", "avatar": None},
            "content": "",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "pinned": False,
            "type": 0,
        },
        http,
    )


def _thread_at(http: Any, guild_id: int, channel_id: int, thread_id: int) -> Any:
    """Build a thread that can be used without having to fetch it."""
    return rcrd.Channel.from_dict(
        {
            "id": str(thread_id),
            "type": int(rcrd.ChannelType.PRIVATE_THREAD),
            "guild_id": str(guild_id),
            "parent_id": str(channel_id),
        },
        http,
    )


def _thread(http: Any, info: TicketInfo) -> Any:
    if info.thread_id is None:
        raise SupportError(
            N_(
                "The thread of this ticket was deleted. It can be created again in the dashboard."
            )
        )
    return _thread_at(http, info.guild_id, info.channel_id, info.thread_id)


def _created_at(snowflake: int) -> datetime:
    return datetime.fromtimestamp(((snowflake >> 22) + _DISCORD_EPOCH) / 1000, UTC)


def _snowflake(when: datetime) -> int:
    return max(int(when.timestamp() * 1000) - _DISCORD_EPOCH, 0) << 22


def _missing(permissions: rcrd.Permissions) -> list[str]:
    if permissions & _P.ADMINISTRATOR:
        return []
    return [name for flag, name in _NEEDED.items() if not permissions & flag]


def copy_message(message: rcrd.Message) -> MessageInfo | None:
    """What has to be saved of a message, or ``None`` if nobody wrote it."""
    author = message.author
    if (
        author is None
        or author.bot
        or message.webhook_id is not None
        or message.kind not in (rcrd.MessageType.DEFAULT, rcrd.MessageType.REPLY)
    ):
        return None
    member = message.member
    name = (member.nick if member is not None else None) or author.display_name
    content = message.content
    for sticker in message.sticker_items:
        content += f"\n[{sticker.name}]"
    return MessageInfo(
        message.id,
        author.id,
        name,
        content.strip(),
        [
            {
                "name": item.filename[:200],
                "url": item.url,
                "size": item.size,
                "type": item.content_type or "",
            }
            for item in message.attachments
        ],
        _created_at(message.id),
        datetime.fromisoformat(message.edited_timestamp)
        if message.edited_timestamp
        else None,
    )


class SupportDesk:
    """Creates the threads of the tickets, and makes them show what the database says.

    There is a single loop for every server. A task only exists while something is being done with a
    ticket, and only the IDs of the threads and of the agents are kept in memory.
    """

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.events: dict[Status, AutomationEvent] = {}
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._workers = asyncio.Semaphore(_WORKERS)
        self._jobs: dict[Hashable, asyncio.Task[None]] = {}
        self._not_before: dict[Hashable, float] = {}
        self._reload = True
        # The roles and the people of each department, by server.
        self._teams: dict[int, dict[int, tuple[frozenset[int], frozenset[int]]]] = {}
        self._agents: dict[int, dict[int, frozenset[int]]] = {}
        self._threads: dict[int, int] = {}
        self._behind: set[int] = set()
        self._to_sync: set[int] = set()
        self._off: frozenset[int] = frozenset()  # servers with the module turned off
        self._unsubscribe = [
            Database.events.subscribe("support_queue", self._on_queue),
            Database.events.subscribe("support_config", self._on_config),
            Database.events.subscribe("modules", self._on_queue),
        ]

    # -- lifecycle

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="support")

    async def stop(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        tasks = [*self._jobs.values()]
        if self._task is not None:
            tasks.append(self._task)
            self._task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _on_queue(self, event: DatabaseEvent) -> None:
        self._wake.set()

    def _on_config(self, event: DatabaseEvent) -> None:
        self._reload = True
        self._wake.set()

    def wake(self, *, reload: bool = False) -> None:
        """Do now what has just been saved."""
        self._reload = self._reload or reload
        self._wake.set()

    # -- loop

    async def _run(self) -> None:
        # The database connects after loading the modules.
        while not Database.is_initialized():
            await asyncio.sleep(0.5)
        tick_at = purge_at = 0.0
        loaded = False
        while True:
            delay: float = _IDLE
            try:
                if not loaded:
                    self._threads = await store.threads() | self._threads
                    loaded = True
                if self._reload:
                    self._reload = False
                    try:
                        await self._load_teams()
                    except Exception:
                        self._reload = True
                        raise
                await self._check_switches()
                if monotonic() >= tick_at:
                    tick_at = monotonic() + _TICK
                    await self._tick()
                if monotonic() >= purge_at:
                    purge_at = monotonic() + 3600
                    await store.purge()
                for panel in await store.stale_panels(self._off):
                    delay = min(
                        delay, self._launch(("panel", panel.id), self._publish, panel)
                    )
                for guild_id in self._to_sync - self._off:
                    delay = min(
                        delay,
                        self._launch(("agents", guild_id), self._sync_agents, guild_id),
                    )
                tickets = {
                    *await store.stale_tickets(self._off),
                    *await store.pending_actions(self._off),
                    *self._behind,
                }
                for ticket_id in tickets:
                    delay = min(
                        delay, self._launch(ticket_id, self._process, ticket_id)
                    )
                delay = min(delay, tick_at - monotonic())
            except Exception:
                _log.exception("Could not check the tickets")
                delay = 10
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), min(max(delay, 0.1), _IDLE))
            self._wake.clear()

    def _launch(
        self, key: Hashable, work: Callable[..., Awaitable[None]], *args: Any
    ) -> float:
        """Start working on something. Returns in how many seconds it has to be checked again."""
        if key in self._jobs:
            return _IDLE  # it wakes up the loop when it finishes
        wait = self._not_before.get(key, 0) - monotonic()
        if wait > 0:
            return wait
        self._jobs[key] = asyncio.create_task(
            self._work(key, work, *args), name=f"support-{key}"
        )
        return _IDLE

    async def _work(
        self, key: Hashable, work: Callable[..., Awaitable[None]], *args: Any
    ) -> None:
        # Leaves some time between two updates, even if something keeps it pending.
        gap: float = 1
        try:
            async with self._workers:
                await work(*args)
        except SupportError as error:
            _log.debug("Support job %s: %s", key, error)
        except Exception:
            _log.exception("Support job %s failed, it will be retried", key)
            gap = _RETRY
        finally:
            now = monotonic()
            self._not_before = {k: v for k, v in self._not_before.items() if v > now}
            self._not_before[key] = now + gap
            self._jobs.pop(key, None)
            self._wake.set()

    def _later(
        self, name: str, work: Callable[..., Awaitable[None]], *args: Any
    ) -> None:
        """Do something that nobody has to wait for."""
        self._launch((name, monotonic()), work, *args)

    async def _language(self, guild_id: int) -> AbstractContextManager[None]:
        """Use the language of a server, for what is not the answer to a command or a button."""
        return self.bot.use_locale(await self.bot.languages.resolve(guild_id))

    async def _check_switches(self) -> None:
        """Find out which servers turned the module off, and catch up with the ones that are back."""
        off = await self.bot.switches.disabled_guilds(__name__)
        for guild_id in self._off - off:
            self._to_sync.add(guild_id)
            self._behind |= {
                ticket_id
                for ticket_id, _ in (await store.last_messages(guild_id)).values()
            }
        self._off = off

    async def _tick(self) -> None:
        # Conversations are still erased on time in the servers where the module is off.
        for info, target, escalated in await store.overdue(self._off):
            self._later("notify", self._notify, info, Notice.OVERDUE, target)
            if escalated:
                self._tell(info)
        for ticket_id, guild_id in await store.inactive(self._off):
            with suppress(SupportError):
                self._tell(
                    await store.set_status(ticket_id, guild_id, None, Status.CLOSED)
                )
        for ticket_id, guild_id in await store.expired():
            with suppress(SupportError):
                await store.erase(ticket_id, guild_id)
        for info in await store.unfinished(datetime.now(UTC) - _UNFINISHED):
            await self._undo(info, info.thread_id)

    async def _process(self, ticket_id: int) -> None:
        if ticket_id in self._behind:
            self._behind.discard(ticket_id)
            try:
                await self._catch_up(await store.get(ticket_id))
            except SupportError:
                pass  # it was deleted
            except Exception:
                self._behind.add(ticket_id)
                raise
        while (action := await store.next_action(ticket_id)) is not None:
            await self._act(action)
        # Before reading it, so that a change made in the meantime is not missed.
        info = await store.get(ticket_id)
        if info.stale:
            await store.update_ticket(ticket_id, stale=False)
            try:
                await self._show(await store.get(ticket_id))
            except BaseException:
                await store.update_ticket(ticket_id, stale=True)
                raise

    # -- who is in the team

    async def _load_teams(self) -> None:
        teams: dict[int, dict[int, tuple[frozenset[int], frozenset[int]]]] = {}
        for item in await store.departments():
            teams.setdefault(item.guild_id, {})[item.id] = (
                item.agent_roles,
                item.agent_users,
            )
        self._to_sync |= {
            guild_id
            for guild_id, team in teams.items()
            if self._teams.get(guild_id) != team
        }
        self._teams = teams
        for guild_id in self._agents.keys() - teams.keys():
            del self._agents[guild_id]

    def _departments_of(
        self, guild_id: int, user_id: int, roles: Collection[int]
    ) -> frozenset[int]:
        return frozenset(
            department_id
            for department_id, (team, users) in self._teams.get(guild_id, {}).items()
            if user_id in users or not team.isdisjoint(roles)
        )

    async def _sync_agents(self, guild_id: int) -> None:
        """Work out all the agents of a server again, after a restart or a change."""
        self._to_sync.discard(guild_id)
        try:
            cache = self.bot.cache
            guild = cache.guild(guild_id)
            if guild is None:
                return  # its GUILD_CREATE asks for it again
            found: dict[int, tuple[str, frozenset[int]]] = {}
            after = 0
            while True:
                # A page at a time, as they do not have to be all in memory.
                page = await guild.fetch_members(limit=1000, after=after)
                for member in page:
                    departments = self._departments_of(
                        guild_id, member.id, member.roles
                    )
                    if departments and not member.bot and len(found) < _MAX_AGENTS:
                        found[member.id] = member.display_name, departments
                if len(page) < 1000:
                    break
                after = max(member.id for member in page)
            current = await store.agents(guild_id)
            for user_id in current.keys() - found.keys():
                await self._set_agent(guild_id, user_id, "", frozenset())
            for user_id, (name, departments) in found.items():
                if current.get(user_id) != departments:
                    await self._set_agent(guild_id, user_id, name, departments)
            self._agents[guild_id] = {
                user_id: departments for user_id, (_, departments) in found.items()
            }
        except Exception:
            self._to_sync.add(guild_id)
            raise

    async def _set_agent(
        self, guild_id: int, user_id: int, name: str, departments: frozenset[int]
    ) -> None:
        before = self._agents.setdefault(guild_id, {}).get(user_id)
        lost = await store.set_agent(guild_id, user_id, name, departments)
        if departments:
            self._agents[guild_id][user_id] = departments
        else:
            self._agents[guild_id].pop(user_id, None)
        # Without knowing what they had, it could be a moderator who entered by themselves.
        if before is None or not before - departments:
            return
        for ticket_id in lost:
            with suppress(SupportError, rcrd.HTTPException):
                info = await store.get(ticket_id)
                if info.department_id in before - departments and info.thread_id:
                    await _thread(self.bot.http, info).remove_thread_member(user_id)
        self.wake()

    async def member_changed(self, guild_id: int, member: rcrd.Member) -> None:
        """Someone could have got or lost the role of a team."""
        if guild_id not in self._teams or member.bot:
            return
        departments = self._departments_of(guild_id, member.id, member.roles)
        known = self._agents.get(guild_id, {}).get(member.id, frozenset())
        if departments != known:
            await self._set_agent(guild_id, member.id, member.display_name, departments)

    async def member_left(self, guild_id: int, user_id: int) -> None:
        if guild_id not in self._teams:
            return
        if user_id in self._agents.get(guild_id, {}):
            await self._set_agent(guild_id, user_id, "", frozenset())
        if not self.bot.automations.loaded:  # it is the one that tells it otherwise
            await store.member_left(guild_id, user_id)

    async def requester_left(self, signal: AutomationSignal) -> None:
        """Called by the automation of the module (core/automations.py)."""
        if signal.guild_id in self._teams:
            await store.member_left(signal.guild_id, int(signal.data["user"]))

    def role_deleted(self, guild_id: int, role_id: int) -> None:
        if any(role_id in roles for roles, _ in self._teams.get(guild_id, {}).values()):
            self._to_sync.add(guild_id)
            self.wake()

    async def actor(self, guild_id: int, member: rcrd.Member) -> Actor:
        """What someone can do right now."""
        permissions = member.permissions
        if permissions is None:  # it is only sent with interactions
            permissions = await member.fetch_permissions()
        # The departments could have just changed in the dashboard.
        departments = await store.departments(guild_id)
        return Actor(
            member.id,
            member.display_name,
            bool(permissions & (_P.MANAGE_GUILD | _P.ADMINISTRATOR)),
            frozenset(
                item.id
                for item in departments
                if item.has_agent(member.id, member.roles)
            ),
        )

    async def _member(self, guild_id: int, user_id: int) -> rcrd.Member:
        try:
            return await self.bot.http.fetch_member(guild_id, user_id)
        except rcrd.NotFound as error:
            raise SupportError(N_("That person is not in the server.")) from error

    # -- panels

    async def _text_channel(self, guild_id: int, channel_id: int) -> Any:
        cache = self.bot.cache
        channel = cache.channel(channel_id)
        try:
            if channel is None:
                channel = await self.bot.http.fetch_channel(channel_id)
        except (rcrd.Forbidden, rcrd.NotFound) as error:
            raise SupportError(
                N_("I cannot see the channel, or it does not exist anymore.")
            ) from error
        # The dashboard chooses the channels, so it is not enough to have an ID.
        if channel.guild_id != guild_id or not isinstance(channel, rcrd.TextChannel):
            raise SupportError(N_("It has to be a normal text channel of this server."))
        return channel

    async def _publish(self, panel: PanelInfo) -> None:
        """Send the message of a panel, update it, or delete it if it is not there anymore."""
        await store.start_publishing(panel.id)
        current = await store.panel(panel.id, panel.guild_id)
        if current is None:
            return
        panel = current
        visible = panel.enabled and not panel.removed
        http = self.bot.http
        old = panel.message_channel_id, panel.message_id
        try:
            if old[0] and old[1] and (not visible or old[0] != panel.channel_id):
                with suppress(rcrd.Forbidden, rcrd.NotFound):
                    await _message(http, old[0], old[1]).delete()
                old = None, None
            if panel.removed:
                await store.remove_panel(panel.id)
                return
            if not visible:
                await store.published(panel.id, (0, 0))
                return
            available = {
                item.id: item
                for item in await store.departments(panel.guild_id)
                if item.enabled
            }
            departments = [
                available[item] for item in panel.departments if item in available
            ]
            if not departments:
                raise SupportError(
                    N_("Choose at least one department that is enabled.")
                )
            channel = await self._text_channel(panel.guild_id, panel.channel_id)
            with await self._language(panel.guild_id):
                parts = views.panel_message(panel, departments)
            if old[0] and old[1]:
                with suppress(rcrd.NotFound):
                    await _message(http, old[0], old[1]).edit(
                        components=parts, allowed_mentions=views.NO_PINGS
                    )
                    await store.published(panel.id, (old[0], old[1]))
                    return
            message = await channel.send(
                components=parts,
                flags=views.COMPONENTS_V2,
                allowed_mentions=views.NO_PINGS,
            )
            try:
                await store.published(panel.id, (channel.id, message.id))
            except BaseException:
                # It would be sent again without knowing about this one.
                await message.delete()
                raise
        except SupportError as error:
            await store.published(panel.id, None, str(error))
        except rcrd.HTTPException as error:
            problem = {
                403: f"I cannot write in <#{panel.channel_id}>. Give me the View Channel and Send Messages permissions there.",
                400: "Discord did not accept the panel. Check the emojis of the departments.",
                404: "The channel does not exist anymore.",
            }.get(error.status)
            await store.published(panel.id, None, problem, retry=problem is None)
            if problem is None:
                raise
        except BaseException:
            with suppress(Exception):
                await store.published(panel.id, None, retry=True)
            raise

    # -- opening tickets

    async def check(self, department: DepartmentInfo, member: rcrd.Member) -> None:
        """Check that someone can open tickets in a department."""
        if not department.enabled:
            raise SupportError(N_("You cannot open tickets for this right now."))
        roles = {*member.roles}
        options = department.options
        if roles & {*options.blocked_roles}:
            raise SupportError(N_("You cannot open tickets here."))
        if options.required_roles and not roles & {*options.required_roles}:
            needed = ", ".join(f"<@&{role}>" for role in options.required_roles)
            if len(options.required_roles) == 1:
                raise SupportError(
                    N_("You need the role {role} to open this ticket."), role=needed
                )
            raise SupportError(
                N_("You need one of these roles to open this ticket: {roles}."),
                roles=needed,
            )

    async def _parent(self, department: DepartmentInfo, user_id: int) -> Any:
        """The channel for the threads of a department, once it is known that they can be created."""
        try:
            channel = await self._text_channel(
                department.guild_id, department.channel_id
            )
            me = self.bot.user
            assert me is not None
            missing = _missing(await channel.fetch_permissions_for(me.id))
            if missing:
                raise SupportError(
                    N_("I need these permissions in {channel}: {permissions}."),
                    channel=f"<#{channel.id}>",
                    permissions=missing,
                )
        except SupportError as error:
            await store.set_department_problem(department.id, str(error))
            raise SupportError(
                N_(
                    "Tickets cannot be opened here right now. Tell the team of the server:\n> {problem}"
                ),
                problem=error,
            ) from error
        if department.problem:
            await store.set_department_problem(department.id, None)
        permissions = await channel.fetch_permissions_for(user_id)
        if not permissions & _P.ADMINISTRATOR and (
            not permissions & _P.VIEW_CHANNEL
            or not permissions & _P.SEND_MESSAGES_IN_THREADS
        ):
            raise SupportError(
                N_(
                    "You could not write in the ticket, because you do not have access to {channel}. Tell the team of the server."
                ),
                channel=f"<#{channel.id}>",
            )
        return channel

    async def _create_thread(self, channel: Any, info: TicketInfo) -> Any:
        thread = await channel.create_thread(
            self._thread_name(info),
            kind=rcrd.ChannelType.PRIVATE_THREAD,
            invitable=False,
            auto_archive_duration=_ARCHIVE_AFTER,
            reason=f"Ticket {info.tag}",
        )
        if thread.kind != rcrd.ChannelType.PRIVATE_THREAD:
            with suppress(rcrd.HTTPException):
                await thread.delete()
            raise SupportError(
                N_("Discord did not create a private thread. Try again.")
            )
        return thread

    @staticmethod
    def _thread_name(info: TicketInfo) -> str:
        # The subject is not in it, as the audit log shows it to more people than the thread.
        return f"ticket-{info.number:04}"

    async def open(
        self,
        department: DepartmentInfo,
        member: rcrd.Member,
        source_id: int,
        subject: str,
        answers: list[list[str]],
    ) -> TicketInfo:
        """Open a ticket. If it cannot be done completely, nothing is left behind."""
        await self.check(department, member)
        channel = await self._parent(department, member.id)
        info = await store.reserve(
            department,
            requester_id=member.id,
            requester_name=member.display_name,
            source_id=source_id,
            subject=subject,
            answers=answers,
        )
        thread_id = None
        try:
            thread = await self._create_thread(channel, info)
            thread_id = thread.id
            # If the bot stops now, this is how the thread is found to delete it.
            await store.update_ticket(info.id, thread_id=thread_id)
            await thread.add_thread_member(member.id)
            message = await thread.send(
                components=views.header(replace(info, status=Status.OPEN)),
                flags=views.COMPONENTS_V2,
                allowed_mentions={"users": [str(member.id)]},
            )
            info = await store.opened(info.id, thread_id, message.id)
        except BaseException as error:
            # Even if it is being cancelled, as the ticket would be reserved until the next restart.
            await asyncio.shield(self._undo(info, thread_id))
            if isinstance(error, rcrd.HTTPException):
                problem = _explain(error) or N_("Discord is not working well.")
                raise SupportError(
                    N_(
                        "The ticket could not be opened. {problem} Try again in a moment."
                    ),
                    problem=SupportError(problem),
                ) from error
            raise
        self._threads[thread_id] = info.id
        self._tell(info)
        self._later("invite", self._welcome_team, info)
        return info

    async def _undo(self, info: TicketInfo, thread_id: int | None) -> None:
        """Delete what there is of a ticket that could not be opened."""
        try:
            if thread_id is None and _created_long_ago(info):
                thread_id = await self._find_thread(info)
            if thread_id is not None:
                channel = _thread_at(
                    self.bot.http, info.guild_id, info.channel_id, thread_id
                )
                await channel.delete(reason="The ticket could not be opened")
        except (rcrd.Forbidden, rcrd.NotFound):
            pass
        except rcrd.HTTPException as error:
            _log.warning("Could not delete the thread of a failed ticket: %s", error)
            return  # it is tried again in the next check
        except Exception:
            _log.exception("Could not undo ticket %s", info.id)
            return
        try:
            await store.discard(info.id)
        except Exception:
            _log.exception("Could not discard ticket %s", info.id)

    async def _find_thread(self, info: TicketInfo) -> int | None:
        """Find a thread that was created right before the bot stopped."""
        cache = self.bot.cache
        guild, me = cache.guild(info.guild_id), self.bot.user
        if guild is None or me is None:
            return None
        for thread in (await guild.fetch_active_threads()).threads:
            if (
                thread.owner_id == me.id
                and thread.parent_id == info.channel_id
                and thread.name == self._thread_name(info)
                and abs(_created_at(thread.id) - info.created_at) < _UNFINISHED
            ):
                return thread.id
        return None

    async def _invite(self, info: TicketInfo, user_ids: Iterable[int]) -> None:
        thread = _thread(self.bot.http, info)
        for user_id in dict.fromkeys(user_ids):
            try:
                await thread.add_thread_member(user_id)
            except rcrd.HTTPException as error:
                # An agent who cannot see the channel does not stop the rest.
                _log.debug("Could not add %s to a ticket: %s", user_id, error)

    async def _welcome_team(self, info: TicketInfo) -> None:
        """Add the agents to a new ticket, and announce it."""
        department = info.department
        if department is None:
            return
        people = [info.assignee_id] if info.assignee_id else []
        if department.options.invite_agents:
            people += await store.department_agents(department.id, _MAX_INVITED)
        await self._invite(info, people)
        await self._notify(info, Notice.NEW)
        if info.priority == Priority.URGENT:
            await self._notify(info, Notice.URGENT)

    async def _notify(self, info: TicketInfo, kind: Notice, detail: str = "") -> None:
        """Tell the team about something, if they want to know it."""
        department = info.department
        if department is None or not department.options.notify_channel:
            return
        options = department.options
        if kind not in options.notify:
            return
        role = options.notify_role if kind != Notice.CLOSED else 0
        try:
            channel = await self._text_channel(info.guild_id, options.notify_channel)
            with await self._language(info.guild_id):
                parts = views.notice(info, detail or kind, role)
            await channel.send(
                components=parts,
                flags=views.COMPONENTS_V2,
                allowed_mentions={"roles": [str(role)]} if role else views.NO_PINGS,
            )
        except (SupportError, rcrd.HTTPException) as error:
            _log.info("Could not notify a ticket: %s", error)
            await store.set_department_problem(
                department.id,
                f"I cannot send the notices to <#{options.notify_channel}>. Check my permissions there.",
            )

    async def _recover(self, info: TicketInfo, actor: Actor) -> None:
        """Create again the thread of a ticket."""
        if info.thread_id is not None:
            raise SupportError(N_("This ticket already has a thread."))
        if info.status == Status.CLOSED:
            raise SupportError(N_("This ticket is closed. Reopen it first."))
        if info.department is None:
            raise SupportError(N_("Move the ticket to a department first."))
        channel = await self._parent(info.department, info.requester_id)
        thread = await self._create_thread(channel, info)
        try:
            await thread.add_thread_member(info.requester_id)
            with await self._language(info.guild_id):
                parts = views.header(info)
            message = await thread.send(
                components=parts,
                flags=views.COMPONENTS_V2,
                allowed_mentions={"users": [str(info.requester_id)]},
            )
            info = await store.recovered(
                info.id, actor, channel.id, thread.id, message.id
            )
        except BaseException:
            with suppress(rcrd.HTTPException):
                await asyncio.shield(thread.delete())
            raise
        self._threads[thread.id] = info.id
        await self._invite(info, info.participants)
        self._later("invite", self._invite_team, info)

    async def _invite_team(self, info: TicketInfo) -> None:
        people = [info.assignee_id] if info.assignee_id else []
        if info.department and info.department.options.invite_agents:
            people += await store.department_agents(info.department.id, _MAX_INVITED)
        await self._invite(info, people)

    async def _move_team(self, before: TicketInfo, info: TicketInfo) -> None:
        """Change the people of the thread after moving it to another department."""
        thread = _thread(self.bot.http, info)
        team = self._agents.get(info.guild_id, {})
        for member in await thread.fetch_thread_members():
            user_id = member.user_id
            departments = team.get(user_id or 0, frozenset())
            if (
                user_id
                and user_id != info.requester_id
                and user_id not in info.participants
                and before.department_id in departments
                and info.department_id not in departments
            ):
                await thread.remove_thread_member(user_id)
        await self._invite_team(info)

    # -- the threads

    async def _show(self, info: TicketInfo) -> None:
        """Make the thread show the state of the ticket."""
        closed = info.status == Status.CLOSED
        if closed and info.thread_id is not None:
            self._threads.pop(info.thread_id, None)
        if info.thread_id is None:
            return
        thread = _thread(self.bot.http, info)
        problem = None
        try:
            if closed:
                if info.locked:
                    return
                if info.erased_at is None:
                    await self._edit_header(info)
                    with await self._language(info.guild_id):
                        parts = views.closed()
                    await thread.send(
                        components=parts,
                        flags=views.COMPONENTS_V2,
                        allowed_mentions=views.NO_PINGS,
                    )
                await thread.edit(archived=True, locked=True)
                await store.update_ticket(info.id, locked=True)
            else:
                if info.locked:
                    await thread.edit(archived=False, locked=False)
                    await store.update_ticket(info.id, locked=False)
                self._threads[info.thread_id] = info.id
                await self._edit_header(info)
        except rcrd.HTTPException as error:
            if error.code == _UNKNOWN_CHANNEL:
                await self.thread_deleted(info.thread_id)
                return
            problem = _explain(error)
            if problem is None:
                raise
        if info.problem != problem:
            await store.update_ticket(info.id, problem=problem)

    async def _edit_header(self, info: TicketInfo) -> None:
        assert info.thread_id is not None
        with await self._language(info.guild_id):
            parts = views.header(info)
        if info.header_id is not None:
            message = _message(self.bot.http, info.thread_id, info.header_id)
            try:
                await message.edit(components=parts, allowed_mentions=views.NO_PINGS)
                return
            except rcrd.HTTPException as error:
                if error.code == _ARCHIVED:
                    # Discord hid it because nobody was writing.
                    thread = _thread(self.bot.http, info)
                    await thread.edit(archived=False)
                    await message.edit(
                        components=parts, allowed_mentions=views.NO_PINGS
                    )
                    return
                if error.code != _UNKNOWN_MESSAGE:
                    raise
        sent = await _thread(self.bot.http, info).send(
            components=parts, flags=views.COMPONENTS_V2, allowed_mentions=views.NO_PINGS
        )
        await store.update_ticket(info.id, header_id=sent.id)

    async def thread_deleted(self, thread_id: int) -> None:
        # The closed ones are not in memory, but they are not checked often.
        self._threads.pop(thread_id, None)
        await store.lost_threads(thread_id)

    async def channel_deleted(self, channel_id: int, guild_id: int | None) -> None:
        if guild_id not in self._teams:
            return
        await store.lost_threads(None, channel_id)
        # What was in that channel is not in memory anymore either.
        self._threads = await store.threads()

    # -- messages

    def follows(self, channel_id: int) -> bool:
        """Whether a channel is the thread of a ticket."""
        return channel_id in self._threads

    def ticket_of(self, channel_id: int) -> int | None:
        return self._threads.get(channel_id)

    async def message_sent(self, message: rcrd.Message) -> None:
        ticket_id = self._threads.get(message.channel_id)
        copy = copy_message(message) if ticket_id is not None else None
        if ticket_id is None or copy is None or message.guild_id is None:
            return
        roles = message.member.roles if message.member is not None else ()
        agent = bool(self._departments_of(message.guild_id, copy.author_id, roles))
        try:
            changed = await store.add_message(ticket_id, copy, agent=agent)
        except SupportError:
            self._threads.pop(message.channel_id, None)
            return
        except Exception:
            # It is read again from Discord when the database works.
            self._behind.add(ticket_id)
            raise
        if changed is not None:
            self.wake()

    async def message_edited(self, message: rcrd.Message) -> None:
        if not self.follows(message.channel_id):
            return
        copy = copy_message(message)
        # Discord also sends this when it loads the preview of a link.
        if copy is not None and copy.edited_at is not None:
            await store.edit_message(copy.id, copy.content, copy.edited_at)

    async def messages_deleted(
        self, channel_id: int, message_ids: Collection[int]
    ) -> None:
        if self.follows(channel_id):
            await store.delete_messages(message_ids)

    async def _catch_up(self, info: TicketInfo) -> None:
        """Copy what was written while the bot was not listening."""
        if info.thread_id is None or info.status == Status.CLOSED:
            return
        try:
            messages = await _thread(self.bot.http, info).history(limit=_CATCH_UP)
        except rcrd.HTTPException as error:
            if error.code == _UNKNOWN_CHANNEL:
                await self.thread_deleted(info.thread_id)
                return
            if error.status in (403, 404):
                return
            raise
        if not messages:
            return
        team = self._agents.get(info.guild_id, {})
        changed = False
        for message in sorted(messages, key=lambda item: item.id):
            copy = copy_message(message)
            if copy is None:
                continue
            if await store.add_message(info.id, copy, agent=copy.author_id in team):
                changed = True
            if copy.edited_at is not None:
                await store.edit_message(copy.id, copy.content, copy.edited_at)
        ids = [message.id for message in messages]
        await store.delete_missing(info.id, min(ids), max(ids), ids)
        if changed:
            await store.update_ticket(info.id, stale=True)

    async def guild_available(
        self, guild_id: int, threads: Iterable[rcrd.Channel]
    ) -> None:
        """After connecting, find out what was missed."""
        if guild_id not in self._teams and not self._reload:
            return
        if not await self.bot.switches.is_enabled(guild_id, __name__):
            return
        self._to_sync.add(guild_id)
        last = {
            thread.id: getattr(thread, "last_message_id", None) or 0
            for thread in threads
        }
        for thread_id, (ticket_id, seen) in (
            await store.last_messages(guild_id)
        ).items():
            # The hidden ones are not in the event, and nobody wrote in them recently.
            if last.get(thread_id, 0) > seen:
                self._behind.add(ticket_id)
        self.wake()

    # -- what can be done with a ticket

    async def perform(
        self,
        actor: Actor,
        ticket_id: int,
        guild_id: int,
        kind: str,
        data: dict[str, Any],
        action: ActionInfo | None = None,
    ) -> TicketInfo:
        """Do something in a ticket. Discord and the dashboard use this in the same way."""
        before = await store.get(ticket_id, guild_id)
        if before.status == Status.CREATING:
            raise SupportError(N_("That ticket does not exist anymore."))
        target = ticket_id, guild_id, actor
        info = before
        match kind:
            case "claim":
                info = await store.claim(*target)
            case "assign":
                user_id = int(data["user"]) if data.get("user") else None
                info = await store.assign(*target, user_id)
            case "status":
                info = await store.set_status(*target, Status(data["status"]))
            case "priority":
                info = await store.set_priority(*target, Priority(data["priority"]))
            case "transfer":
                info = await store.transfer(*target, int(data["department"]))
            case "tags":
                info = await store.set_tags(*target, [str(tag) for tag in data["tags"]])
            case "add":
                info = await self._add_person(before, actor, int(data["user"]))
            case "remove":
                info = await store.remove_participant(*target, int(data["user"]))
                if info.thread_id is not None:
                    await self._remove_person(info, int(data["user"]))
            case "note":
                await store.add_note(
                    *target, str(data["text"]), action_id=action.id if action else None
                )
            case "edit_note":
                await store.edit_note(*target, int(data["note"]), str(data["text"]))
            case "delete_note":
                await store.edit_note(*target, int(data["note"]), None)
            case "reply":
                await self._reply(before, actor, str(data["text"]), action)
            case "delete_reply":
                await self._delete_reply(before, actor, int(data["message"]))
            case "erase":
                info = await store.erase(*target)
            case "recover" | "join":
                if not actor.is_staff(before.department_id):
                    raise SupportError(N_("Only the support team can do this."))
                if kind == "recover":
                    await self._recover(before, actor)
                else:
                    await self._join(before, actor)
            case _:
                raise SupportError(N_("That cannot be done."))
        await self._after(before, info, actor)
        self.wake()
        return info

    async def _after(self, before: TicketInfo, info: TicketInfo, actor: Actor) -> None:
        """What people have to know after a change."""
        if info.status != before.status:
            if info.status != Status.OPEN:  # that is only for the new ones
                self._tell(info)
            if info.status == Status.RESOLVED and info.thread_id is not None:
                self._later("say", self._say_solved, info)
            elif info.status == Status.ESCALATED:
                self._later("notify", self._notify, info, Notice.ESCALATED)
            elif info.status == Status.CLOSED:
                self._later("notify", self._notify, info, Notice.CLOSED)
        if info.priority != before.priority and info.priority == Priority.URGENT:
            self._later("notify", self._notify, info, Notice.URGENT)
        if info.thread_id is None or info.status == Status.CLOSED:
            return
        if info.department_id != before.department_id:
            self._later("move", self._move_team, before, info)
        elif info.assignee_id not in (None, before.assignee_id):
            self._later("invite", self._invite, info, [info.assignee_id])

    def _tell(self, info: TicketInfo) -> None:
        """Run the automations of the server about the current status of a ticket."""
        event = self.events.get(info.status)
        if event is not None and self.bot.automations.loaded:
            self._later("automations", self._dispatch, event, info)

    async def _dispatch(self, event: AutomationEvent, info: TicketInfo) -> None:
        name = display_name = info.requester_name
        with suppress(SupportError, rcrd.HTTPException):
            member = await self._member(info.guild_id, info.requester_id)
            display_name = member.display_name
            if member.user is not None:
                name = member.user.username
        self.bot.automations.dispatch(
            event,
            info.guild_id,
            member=AutomationMember(info.requester_id, name, display_name),
            values={
                "ticket::number": info.number,
                "ticket::department": info.department.name if info.department else "",
                "ticket::priority": str(info.priority),
            },
        )

    async def _say_solved(self, info: TicketInfo) -> None:
        with await self._language(info.guild_id):
            parts = views.solved(info)
        with suppress(rcrd.HTTPException):
            await _thread(self.bot.http, info).send(
                components=parts,
                flags=views.COMPONENTS_V2,
                allowed_mentions={"users": [str(info.requester_id)]},
            )

    async def _add_person(
        self, info: TicketInfo, actor: Actor, user_id: int
    ) -> TicketInfo:
        if not actor.is_staff(info.department_id):
            raise SupportError(N_("Only the support team can do this."))
        thread = _thread(self.bot.http, info)
        if user_id == info.requester_id:
            raise SupportError(N_("That person opened the ticket."))
        member = await self._member(info.guild_id, user_id)
        if member.bot:
            raise SupportError(N_("Bots cannot be added."))
        channel = await self._text_channel(info.guild_id, info.channel_id)
        permissions = await channel.fetch_permissions_for(user_id)
        if not permissions & (_P.VIEW_CHANNEL | _P.ADMINISTRATOR):
            raise SupportError(
                N_("That person cannot see {channel}."), channel=f"<#{info.channel_id}>"
            )
        info = await store.add_participant(
            info.id, info.guild_id, actor, user_id, member.display_name
        )
        try:
            await thread.add_thread_member(user_id)
        except BaseException:
            with suppress(SupportError):
                await store.remove_participant(info.id, info.guild_id, actor, user_id)
            raise
        return info

    async def _remove_person(self, info: TicketInfo, user_id: int) -> None:
        with suppress(rcrd.NotFound):
            await _thread(self.bot.http, info).remove_thread_member(user_id)

    async def _join(self, info: TicketInfo, actor: Actor) -> None:
        if info.status == Status.CLOSED:
            raise SupportError(N_("This ticket is closed. Reopen it first."))
        await _thread(self.bot.http, info).add_thread_member(actor.id)

    async def _reply(
        self, info: TicketInfo, actor: Actor, text: str, action: ActionInfo | None
    ) -> None:
        """Send an answer written in the dashboard."""
        if not actor.is_staff(info.department_id):
            raise SupportError(N_("Only the support team can do this."))
        if info.status == Status.CLOSED:
            raise SupportError(N_("This ticket is closed. Reopen it first."))
        text = text.strip()
        if not 0 < len(text) <= views.MAX_REPLY:
            raise SupportError(
                N_("Write an answer of {n} characters at most."), n=views.MAX_REPLY
            )
        thread = _thread(self.bot.http, info)
        with await self._language(info.guild_id):
            content = views.reply(actor.name, text)
        message_id = None
        if action is not None and action.attempts > 1:
            # The bot could have stopped after sending it.
            message_id = await self._find_reply(thread, content, action.created_at)
        if message_id is None:
            message = await thread.send(
                content, allowed_mentions={"users": [str(info.requester_id)]}
            )
            message_id = message.id
        copy = MessageInfo(
            message_id, actor.id, actor.name, text, [], _created_at(message_id)
        )
        await store.add_message(info.id, copy, agent=True, web=True)

    async def _find_reply(
        self, thread: Any, content: str, since: datetime
    ) -> int | None:
        me = self.bot.user
        found = await thread.history(
            limit=_CATCH_UP, after=_snowflake(since - timedelta(seconds=5))
        )
        for message in found:
            if (
                me is not None
                and message.author.id == me.id
                and message.content == content
                and not await store.is_copied(message.id)
            ):
                return message.id
        return None

    async def _delete_reply(
        self, info: TicketInfo, actor: Actor, message_id: int
    ) -> None:
        if not actor.is_staff(info.department_id):
            raise SupportError(N_("Only the support team can do this."))
        author = await store.web_message_author(info.id, message_id)
        if author is None:
            raise SupportError(
                N_("Only answers from the dashboard can be deleted here.")
            )
        if author != actor.id and not actor.manager:
            raise SupportError(N_("Only whoever wrote it can do this."))
        if info.thread_id is not None:
            with suppress(rcrd.NotFound):
                message = _message(self.bot.http, info.thread_id, message_id)
                await message.delete()
        await store.delete_messages([message_id])

    async def _act(self, action: ActionInfo) -> None:
        """Do something that was asked in the dashboard, as if it was done in Discord."""
        try:
            if action.attempts > store.MAX_ATTEMPTS:
                raise SupportError(N_("It was tried many times, but it did not work."))
            # The dashboard already checked it, but they could have lost their role since then.
            member = await self._member(action.guild_id, action.actor_id)
            actor = await self.actor(action.guild_id, member)
            await self.perform(
                actor,
                action.ticket_id,
                action.guild_id,
                action.kind,
                action.data,
                action,
            )
        except SupportError as error:
            await store.finish_action(action.id, str(error))
        except (KeyError, TypeError, ValueError):
            _log.warning("Invalid support action %s (%s)", action.id, action.kind)
            await store.finish_action(action.id, "That cannot be done.")
        except rcrd.HTTPException as error:
            problem = _explain(error)
            if problem is None:
                raise
            await store.finish_action(action.id, problem)
        else:
            await store.finish_action(action.id)


def _created_long_ago(info: TicketInfo) -> bool:
    return datetime.now(UTC) - info.created_at > _UNFINISHED


__all__ = ("SupportDesk", "copy_message")
