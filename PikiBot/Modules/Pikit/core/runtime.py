"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Hashable,
    Sequence,
)
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

import rcrd

from PikiBot.API import Database, DatabaseEvent

from . import guild_settings, planner, state, store, views
from .errors import PikitError
from .notices import send
from .operations import (
    CHANNEL_SETTINGS,
    CreateOperation,
    MoveOperation,
    Operation,
    SetOperation,
    is_rewritten,
    resolve,
    same,
    to_json,
)
from .outside import Outside
from .permissions import PERMISSIONS
from .planner import Batch, Outcome

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .store import RequestInfo, RunInfo

__all__ = ("Pikit",)

_log = logging.getLogger(__name__)

_IDLE = 60
_RETRY = 10
_ATTEMPTS = 5
_WORKERS = 8
_TIMEOUT = 20
"""Seconds to wait for Discord. Longer than that, the value is checked again before going on.

Discord only lets a channel be renamed twice every 10 minutes, and rcrd waits as long as needed."""
_LOCK = 120
"""Seconds until the lock expires. It is renewed before each change, which takes less than that."""
_POSTPONE = 20
_DEADLINE = timedelta(hours=1)
_LATE = timedelta(hours=1)
"""How late something scheduled can start, if the bot was not available at its time."""
_FURTHEST = timedelta(days=90)
_MAX_NAMES = 1000
_MAX_FETCHED_NAMES = 25
_REGIONS_TTL = 3600
_BITRATES = {0: 96000, 1: 128000, 2: 256000, 3: 384000}
"""The best sound quality for each level of boosts."""
_REQUIRE_TAG = 1 << 4
_ONLY_EDIT = ("flags", "rtc_region", "video_quality_mode")
_LOOKS = 3
_LOOK_GAP = 2.0
"""How many times, and with how many seconds in between, something is looked for in the audit log."""
_CHANNEL_FIELDS = {
    "topic": "topic",
    "nsfw": "nsfw",
    "slowmode": "rate_limit_per_user",
    "thread_slowmode": "default_thread_rate_limit_per_user",
    "archive_after": "default_auto_archive_duration",
    "bitrate": "bitrate",
    "user_limit": "user_limit",
    "video_quality": "video_quality_mode",
    "region": "rtc_region",
    "kind": "kind",
    "sort_order": "default_sort_order",
    "layout": "default_forum_layout",
}
"""How rcrd calls what can be changed in a channel."""
_FEATURES = frozenset({"COMMUNITY", "NEWS", "ROLE_ICONS", "ENHANCED_ROLE_COLORS"})
"""The ones that decide what can be changed."""
_MANAGE_GUILD = rcrd.Permissions.MANAGE_GUILD | rcrd.Permissions.ADMINISTRATOR


class _Busy(Exception):
    """Another process has the lock of the server."""


def _mark(run: RunInfo, operation: Operation) -> str:
    """How the reasons of a change start. No other change of any attempt has the same one."""
    return f"Pikit #{run.number} [{run.id}] {operation.id}"


def _needed(settings: store.SettingsInfo, risks: Collection[str]) -> int:
    """How many approvals a proposal needs."""
    if settings.sensitive and risks:
        return max(settings.approvals, 1)
    return settings.approvals


def _is_temporary(error: BaseException) -> bool:
    """Whether it could work later. Discord may have done what it was asked for."""
    if isinstance(error, TimeoutError):
        return True
    return isinstance(error, rcrd.HTTPException) and (
        error.status is None or error.status == 429 or error.status >= 500
    )


def _emoji(found: rcrd.ForumTag | rcrd.DefaultReaction | None) -> str:
    """An emoji as it is written in the proposals: the ID of a custom one, or the character."""
    if found is None:
        return ""
    # Discord sends 0 or an empty text for the tags without one.
    return str(found.emoji_id) if found.emoji_id else found.emoji_name or ""


def _to_emoji(value: str) -> dict[str, str | None]:
    if value.isdecimal():
        return {"emoji_id": value, "emoji_name": None}
    return {"emoji_id": None, "emoji_name": value or None}


def _channel(channel: rcrd.Channel) -> state.Channel:
    kind = int(channel.kind)
    settings: dict[str, Any] = {}
    for path, attribute in _CHANNEL_FIELDS.items():
        if path != "kind" and kind in CHANNEL_SETTINGS[path][0]:
            value = getattr(channel, attribute)
            settings[path] = state.CHANNEL_DEFAULTS[path] if value is None else value
            if isinstance(value, int) and not isinstance(value, bool):
                settings[path] = int(value)  # not an enum
    if kind in CHANNEL_SETTINGS["require_tag"][0]:
        settings["require_tag"] = bool(int(channel.flags) & _REQUIRE_TAG)
        settings["reaction"] = _emoji(channel.default_reaction_emoji)
        settings["tags"] = [
            {
                "id": None if tag.id is None else str(tag.id),
                "name": tag.name,
                "emoji": _emoji(tag),
                "locked": tag.moderated,
            }
            for tag in channel.available_tags
        ]
    return state.Channel(
        channel.id,
        channel.name or "",
        kind,
        channel.parent_id,
        channel.position or 0,
        {
            item.id: state.Overwrite(
                int(item.allow), int(item.deny), item.kind is rcrd.OverwriteType.MEMBER
            )
            for item in channel.permission_overwrites
        },
        settings,
    )


def _role(role: rcrd.Role) -> state.Role:
    found = role.colors
    colors = [role.color] if found is None else [
        found.primary_color, found.secondary_color, found.tertiary_color
    ]  # fmt: skip
    written = [f"#{color:06x}" for color in colors if color is not None]
    return state.Role(
        role.id,
        int(role.permissions),
        role.name,
        role.position,
        role.managed,
        {
            # Discord uses black for the roles without a colour.
            "colors": "" if written == ["#000000"] else ",".join(written),
            "icon": role.unicode_emoji or ("image" if role.icon else ""),
            "hoist": role.hoist,
            "mentionable": role.mentionable,
        },
    )


def _server(
    guild: rcrd.Guild,
    channels: Sequence[rcrd.Channel],
    me: rcrd.Member,
    rules: Sequence[rcrd.AutoModerationRule] | None = None,
    onboarding: rcrd.Onboarding | None = None,
) -> state.Server:
    return state.Server(
        guild.id,
        guild.owner_id,
        {role.id: _role(role) for role in guild.roles},
        {item.id: _channel(item) for item in channels},
        _who(me),
        _BITRATES.get(int(guild.premium_tier), _BITRATES[0]),
        _FEATURES.intersection(guild.features),
        {item.id: item.name or "" for item in guild.emojis if item.id is not None},
        frozenset(
            id
            for id in (guild.rules_channel_id, guild.public_updates_channel_id)
            if id is not None
        ),
        guild.name,
        guild_settings.server_settings(guild),
        None
        if rules is None
        else {
            item.id: guild_settings.rule(item)
            for item in rules
            if int(item.trigger_type) in state.RULE_TYPES
        },
        None if onboarding is None else guild_settings.onboarding(onboarding),
    )


def _with(server: state.Server, kind: str, found: Any) -> state.Server:
    """The server with how Discord has something now."""
    match kind:
        case "role":
            return server.with_role(_role(found))
        case "rule":
            return server.with_rule(guild_settings.rule(found))
        case "server":
            settings = guild_settings.server_settings(found)
            return replace(server, name=found.name, settings=settings)
        case "onboarding":
            return replace(server, onboarding=guild_settings.onboarding(found))
    return server.with_channel(_channel(found))


def _who(member: rcrd.Member) -> state.Who:
    until = member.communication_disabled_until
    return state.Who(
        member.id,
        frozenset(member.roles),
        until is not None and datetime.fromisoformat(until) > datetime.now(UTC),
    )


def _channel_changes(
    channel: rcrd.Channel | None,
    current: state.Channel,
    operations: Sequence[Operation],
) -> dict[str, Any]:
    """What to send to edit a channel."""
    sent: dict[str, Any] = {}
    permissions = []
    for item in operations:
        if isinstance(item, MoveOperation):
            sent["parent_id"] = item.after.parent
        elif not isinstance(item, SetOperation):
            continue
        elif item.permission is not None:
            permissions.append(item)
        elif item.path == "name":
            sent["name"] = item.after
        elif item.path == "require_tag":
            flags = int(channel.flags) & ~_REQUIRE_TAG if channel else 0
            sent["flags"] = flags | (_REQUIRE_TAG if item.after else 0)
        elif item.path == "reaction":
            sent["default_reaction_emoji"] = (
                _to_emoji(item.after) if item.after else None
            )
        elif item.path == "tags":
            # One that was deleted has to be created again, without its old ID.
            known = {tag["id"] for tag in current.settings["tags"]}
            sent["available_tags"] = [
                {
                    **({"id": tag["id"]} if tag["id"] in known - {None} else {}),
                    "name": tag["name"],
                    "moderated": tag["locked"],
                    **_to_emoji(tag["emoji"]),
                }
                for tag in item.after
            ]
        else:
            sent[_CHANNEL_FIELDS[item.path]] = item.after
    if permissions:
        # Discord replaces all of them, so the ones that do not change are sent too.
        sent["permission_overwrites"] = _overwrites(
            planner.with_overwrites(current, permissions)
        )
    return sent


def _overwrites(channel: state.Channel) -> list[dict[str, Any]]:
    return [
        {
            "id": str(id),
            "type": int(item.is_member),
            "allow": str(item.allow),
            "deny": str(item.deny),
        }
        for id, item in channel.overwrites.items()
    ]


def _role_changes(
    current: state.Role, operations: Sequence[Operation]
) -> dict[str, Any]:
    """What to send to edit a role."""
    sent: dict[str, Any] = {}
    permissions = current.permissions
    for item in operations:
        if not isinstance(item, SetOperation):
            continue
        if item.permission is not None:
            mask = PERMISSIONS[item.permission]
            permissions = permissions & ~mask | (mask if item.after else 0)
            sent["permissions"] = permissions
        elif item.path == "colors":
            colors = [int(color[1:], 16) for color in item.after.split(",") if color]
            sent["colors"] = {
                f"{name}_color": colors[index] if index < len(colors) else None
                for index, name in enumerate(("primary", "secondary", "tertiary"))
            }
            if not colors:
                sent["colors"]["primary_color"] = 0  # Discord calls it like this
        elif item.path == "icon":
            sent["unicode_emoji"] = item.after or None
        else:
            sent[item.path] = item.after
    return sent


def _creation(
    operation: CreateOperation, channel: state.Channel, settings: Sequence[Operation]
) -> dict[str, Any]:
    """What to send to create a channel, except for its permissions."""
    changes = _channel_changes(None, channel, settings)
    changes.pop("permission_overwrites", None)
    sent = {"name": operation.name, "kind": operation.kind, **changes}
    if operation.parent is not None:
        sent["parent_id"] = operation.parent
    # Discord only accepts these ones when the channel already exists.
    return {key: value for key, value in sent.items() if key not in _ONLY_EDIT}


def _missing(
    operation: CreateOperation,
    wanted: state.Channel,
    made: rcrd.Channel,
    settings: Sequence[Operation],
) -> dict[str, Any]:
    """What is left to send after creating a channel, if there is something."""
    now = _channel(made)
    sent = {
        key: value
        for key, value in _channel_changes(made, now, settings).items()
        if key in _ONLY_EDIT
    }
    is_same = operation.synced or dict(now.overwrites) == dict(wanted.overwrites)
    if not is_same:
        sent["permission_overwrites"] = _overwrites(wanted)
    return sent


def _describe(
    server: state.Server, members: dict[int, str], regions: Sequence[Any] = ()
) -> dict[str, Any]:
    """What the editor needs. The IDs are strings, because JavaScript loses precision with them.

    Permissions are strings too, as they do not fit in the numbers of JavaScript.
    """
    me = server.me
    base = server.base(me)
    manages_roles = planner.has(base, "manage_roles")
    return {
        "channels": [
            {
                "id": str(item.id),
                "name": item.name,
                "type": item.type,
                "parent": None if item.parent_id is None else str(item.parent_id),
                "position": item.position,
                "locked": not server.can_edit(me, item),
                "digest": state.digest(item),
                "settings": dict(item.settings),
                "overwrites": {
                    str(id): [str(found.allow), str(found.deny)]
                    for id, found in item.overwrites.items()
                },
                "permissions": planner.has(
                    server.permissions(me, item), "manage_roles"
                ),
            }
            for item in sorted(server.channels.values(), key=lambda item: item.id)
            if item.type in state.CHANNEL_TYPES
        ],
        "roles": [
            {
                "id": str(item.id),
                "name": item.name,
                "position": item.position,
                "permissions": str(item.permissions),
                "managed": item.managed,
                "locked": item.managed
                or not manages_roles
                or not server.outranks(me, item),
                "digest": state.digest(item),
                "settings": dict(item.settings),
            }
            for item in sorted(server.roles.values(), key=lambda role: role.id)
        ],
        "members": {str(id): name for id, name in sorted(members.items())},
        "bits": {name: value.bit_length() - 1 for name, value in PERMISSIONS.items()},
        "everyone": str(server.id),
        # Its own role, to let it see what is hidden from everyone.
        "me": next(
            (str(id) for id in sorted(me.roles) if server.roles[id].managed), None
        )
        if not planner.has(base, "administrator")
        else None,
        "needed": [str(id) for id in sorted(server.needed)],
        "mine": str(base & sum(PERMISSIONS.values())),
        "max_bitrate": server.max_bitrate,
        "features": sorted(server.features),
        "emojis": [[str(id), name] for id, name in sorted(server.emojis.items())],
        "regions": regions,
        "server": {"id": str(server.id), "name": server.name, **server.settings},
        "rules": None
        if server.rules is None
        else [
            {
                "id": str(item.id),
                "name": item.name,
                "type": item.kind,
                "digest": state.digest(item),
                "settings": dict(item.settings),
            }
            for item in sorted(server.rules.values(), key=lambda item: item.id)
        ],
        "onboarding": server.onboarding and dict(server.onboarding),
        "manages": planner.has(base, "manage_guild"),
    }


class Pikit:
    """Answers what the dashboard asks for, and makes the changes in Discord.

    There is a single loop for every server, and what is pending is always read from the database, so
    a restart does not lose anything.
    """

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._workers = asyncio.Semaphore(_WORKERS)
        self._jobs: dict[Hashable, asyncio.Task[None]] = {}
        self._not_before: dict[Hashable, float] = {}
        self._regions: list[list[str]] = []
        self._regions_until = 0.0
        self._names: dict[int, str] = {}
        """Of the members with their own permissions in a channel, which are only a few."""
        self.outside = Outside(self)
        self._unsubscribe = [
            Database.events.subscribe(topic, self._on_event)
            for topic in ("pikit_queue", "modules")
        ]

    # -- lifecycle

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="pikit")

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

    def _on_event(self, event: DatabaseEvent) -> None:
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    # -- loop

    async def _loop(self) -> None:
        # The database connects after loading the modules.
        while not Database.is_initialized():
            await asyncio.sleep(0.5)
        purge_at = 0.0
        while True:
            try:
                if monotonic() >= purge_at:
                    purge_at = monotonic() + 3600
                    await store.purge()
                delay = await self._check()
            except Exception:
                _log.exception("Could not check the proposals")
                delay = _RETRY
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), min(max(delay, 0.1), _IDLE))
            self._wake.clear()

    async def _check(self) -> float:
        """Start everything that is pending. Returns in how many seconds to look again."""
        delay: float = _IDLE
        off = await self.bot.switches.disabled_guilds(__name__)
        for guild_id in await store.waiting_guilds(off):
            delay = min(
                delay, self._launch(("requests", guild_id), self._answer, guild_id)
            )
        # Also the ones of the servers that turned the module off, to stop them.
        for run_id, guild_id, retry_at in await store.running():
            wait = 0.0
            if retry_at is not None:
                wait = (retry_at - datetime.now(UTC)).total_seconds()
            if wait <= 0:
                wait = self._launch(("run", run_id), self._follow, run_id, guild_id)
            delay = min(delay, wait)
        for item in await store.scheduled(_IDLE):
            wait = (item.at - datetime.now(UTC)).total_seconds()
            if wait <= 0:
                key = "scheduled", item.proposal_id
                wait = self._launch(key, self._start_scheduled, item)
            delay = min(delay, wait)
        for notice in await store.notices(off):
            key = "notice", notice.proposal_id
            delay = min(delay, self._launch(key, self._notify, notice))
        delay = min(delay, await store.next_notice())
        ready, later = self.outside.due()
        for guild_id in ready:
            work = self.outside.forget if guild_id in off else self._look
            delay = min(delay, self._launch(("outside", guild_id), work, guild_id))
        return min(delay, later)

    def _launch(
        self, key: Hashable, work: Callable[..., Awaitable[None]], *args: Any
    ) -> float:
        if key in self._jobs:
            return _IDLE  # it wakes up the loop when it finishes
        wait = self._not_before.get(key, 0) - monotonic()
        if wait > 0:
            return wait
        self._jobs[key] = asyncio.create_task(
            self._work(key, work, *args), name=f"pikit-{key}"
        )
        return _IDLE

    async def _work(
        self, key: Hashable, work: Callable[..., Awaitable[None]], *args: Any
    ) -> None:
        gap: float = 0
        try:
            async with self._workers:
                await work(*args)
        except (_Busy, store.LockLost):
            gap = 1
        except Exception as error:
            if _is_temporary(error):
                _log.warning("Pikit job %s will be retried: %r", key, error)
            else:
                _log.exception("Pikit job %s failed, it will be retried", key)
            gap = _RETRY
        finally:
            now = monotonic()
            self._not_before = {k: v for k, v in self._not_before.items() if v > now}
            if gap:
                self._not_before[key] = now + gap
            self._jobs.pop(key, None)
            self._wake.set()

    async def _look(self, guild_id: int) -> None:
        async with self._locked(guild_id):
            await self.outside.look(guild_id)

    async def _notify(self, notice: store.NoticeInfo) -> None:
        """Send or edit the message of a proposal."""
        proposal = await store.proposal(notice.guild_id, notice.proposal_id)
        settings = await store.settings(notice.guild_id)
        found = await store.verdicts(proposal)
        approvals = sum(verdict == "approve" for verdict in found.values())
        needed = _needed(settings, proposal.risks)
        # Nobody is using a command here, so the language has to be chosen.
        language = await self.bot.languages.resolve(notice.guild_id)
        with self.bot.use_locale(language):
            parts = views.notice(
                proposal,
                approvals,
                needed,
                self.bot.dashboard_url,
                asked="changes" in found.values(),
            )
        message_id = await send(self.bot, notice, parts)
        await store.save_notice(notice, message_id)

    @asynccontextmanager
    async def _locked(self, guild_id: int) -> AsyncGenerator[str]:
        token = uuid4().hex
        if not await store.lock(guild_id, token, _LOCK):
            raise _Busy
        try:
            yield token
        finally:
            # If it fails, or if the bot is stopping too quickly, it expires by itself.
            with suppress(Exception):
                await asyncio.shield(store.unlock(guild_id, token))

    # -- Discord

    async def read(self, guild_id: int) -> state.Server:
        """How the server is right now, without using the cache."""
        if self.bot.user is None:
            raise TimeoutError
        async with asyncio.timeout(_TIMEOUT):
            guild = await self.bot.http.fetch_guild(guild_id, with_counts=False)
            channels, me = await asyncio.gather(
                guild.fetch_channels(), guild.fetch_member(self.bot.user.id)
            )
            found = _server(guild, channels, me)
            rules = onboarding = None
            if planner.has(found.base(found.me), "manage_guild"):
                rules = await self._or_none(guild.fetch_auto_moderation_rules())
            if "COMMUNITY" in found.features:
                onboarding = await self._or_none(guild.fetch_onboarding())
        return _server(guild, channels, me, rules, onboarding)

    async def _or_none(self, request: Awaitable[Any]) -> Any:
        """What Discord answers, or ``None`` if it does not let the bot read it."""
        try:
            return await request
        except rcrd.HTTPException as error:
            # Something new that rcrd cannot read should not stop everything else.
            if _is_temporary(error) and "json error" not in str(error):
                raise
            return None

    def cached(self, guild_id: int) -> state.Server | None:
        """How the server is, from the events of Discord. It can be a bit late."""
        cache = self.bot.cache
        guild = cache.guild(guild_id)
        if guild is None or self.bot.user is None:
            return None
        me = cache.member(guild_id, self.bot.user.id)
        if me is None:
            return None
        return _server(guild, cache.guild_channels(guild_id), me)

    async def name_of(self, server: state.Server, user_id: int) -> str:
        """How a member is called."""
        if user_id not in self._names:
            try:
                member = await self._member(server.id, user_id)
            except (PikitError, TimeoutError, rcrd.HTTPException):
                return ""
            self._names[user_id] = member.display_name
        return self._names[user_id]

    def names_in(self, path: str) -> dict[str, Any]:
        """How the member whose permissions change is called, if it is one."""
        if not path.startswith("overwrites."):
            return {}
        id = path.split(".")[1]
        name = self._names.get(int(id))
        return {id: [name, "member"]} if name else {}

    async def _members(self, server: state.Server) -> dict[int, str]:
        """How the members with their own permissions in a channel are called."""
        found = {
            id
            for channel in server.channels.values()
            for id, item in channel.overwrites.items()
            if item.is_member
        }
        missing = [id for id in sorted(found) if id not in self._names]

        async def fetch(user_id: int) -> None:
            try:
                member = await self._member(server.id, user_id)
            except (PikitError, TimeoutError, rcrd.HTTPException):
                return  # it is shown without its name
            self._names[user_id] = member.display_name

        await asyncio.gather(*(fetch(id) for id in missing[:_MAX_FETCHED_NAMES]))
        while len(self._names) > _MAX_NAMES:
            self._names.pop(next(iter(self._names)))
        return {id: self._names[id] for id in found if id in self._names}

    async def _save_snapshot(self, server: state.Server) -> None:
        members = await self._members(server)
        await store.save_snapshot(
            server.id, _describe(server, members, await self._voice_regions())
        )

    async def _voice_regions(self) -> list[list[str]]:
        """The IDs and the names of the regions, which are the same for every server."""
        if monotonic() >= self._regions_until:
            try:
                async with asyncio.timeout(_TIMEOUT):
                    found = await self.bot.http.fetch_voice_regions()
            except (TimeoutError, rcrd.HTTPException) as error:
                _log.warning("Could not read the voice regions: %r", error)
            else:
                self._regions = [[r.id, r.name] for r in found if not r.deprecated]
                self._regions_until = monotonic() + _REGIONS_TTL
        return self._regions

    def _called(
        self, server: state.Server, operations: Sequence[Operation]
    ) -> dict[str, Any]:
        """How everything that some changes mention is called, with what it is.

        It is saved with them, to understand them when it does not exist anymore.
        """
        server = planner.with_new(server, operations)
        ids: set[int | None] = set()
        for item in operations:
            ids |= item.mentions()
            if isinstance(item, MoveOperation):
                now = planner.place(server, item.type, item.target)
                if now is not None:
                    ids |= {now.parent, now.after}
        names: dict[str, Any] = {}
        for id in ids - {None}:
            assert id is not None
            key = str(state.to_key(id))
            if id in server.channels:
                names[key] = [server.channels[id].name, server.channels[id].type]
            elif id in server.roles:
                names[key] = [server.roles[id].name, "role"]
            elif id in (server.rules or {}):
                names[key] = [(server.rules or {})[id].name, "rule"]
            elif id in self._names:
                names[key] = [self._names[id], "member"]
        return names

    async def _member(self, guild_id: int, user_id: int) -> rcrd.Member:
        try:
            async with asyncio.timeout(_TIMEOUT):
                return await self.bot.http.fetch_member(guild_id, user_id)
        except rcrd.NotFound:
            raise PikitError("not_member") from None

    # -- requests

    async def _answer(self, guild_id: int) -> None:
        """Do what the dashboard asked for in a server, in order."""
        while (request := await store.next_request(guild_id)) is not None:
            error = None
            try:
                await self._handle(request)
            except PikitError as found:
                error = found.code
            except _Busy:
                raise
            except Exception as found:
                if request.attempts + 1 < _ATTEMPTS:
                    await store.count_attempt(request.id)
                    raise
                _log.exception("Pikit request %s failed", request.id)
                error = "unanswered" if _is_temporary(found) else "failed"
            await store.finish_request(request.id, error)
            self._wake.set()

    async def _handle(self, request: RequestInfo) -> None:
        match request.kind:
            case "check":
                await self._compare(request)
            case "apply":
                await self._start(request)
            case "undo":
                await store.undo(request, (await self._manager(request)).display_name)
            case "cancel":
                await self._manager(request)
                await store.move(request, store.Status.CANCELLED)
            case "review" | "draft":
                await self._manager(request)
                await store.move(request, store.Status(request.kind))
            case "approve" | "changes":
                await self._review(request)
            case "restore":
                name = (await self._manager(request)).display_name
                await store.restore(request, name)
            case "schedule":
                await self._start(request, self._when(request))
            case "unschedule":
                await self._manager(request)
                await store.unschedule(request)
            case "duplicate":
                proposal = await store.proposal(request.guild_id, request.proposal_id)
                await self._use(
                    request, proposal.title, proposal.read(), proposal.names
                )
            case "template":
                template = await store.template(
                    request.guild_id, (request.data or {}).get("template")
                )
                await self._use(request, template.name, template.read(), template.names)
            case _:
                raise PikitError("invalid")

    async def act(
        self,
        kind: str,
        guild_id: int,
        proposal_id: int,
        actor_id: int,
        edit: int,
        data: dict[str, Any] | None = None,
    ) -> None:
        """Do what someone asked for from Discord, like if it came from the dashboard."""
        request = store.RequestInfo(
            0, guild_id, proposal_id, actor_id, kind, edit, 0, False, data
        )
        try:
            await self._handle(request)
        except _Busy:
            raise PikitError("busy") from None
        except Exception as error:
            if isinstance(error, PikitError) or not _is_temporary(error):
                raise
            raise PikitError("unanswered") from error
        finally:
            self._wake.set()

    async def _can_review(
        self, server: state.Server, member: rcrd.Member, settings: store.SettingsInfo
    ) -> bool:
        """Whether someone can review now. It depends on the roles that they have at each moment."""
        # Without any of the roles that were chosen, the server would be stuck.
        roles = settings.reviewer_roles & server.roles.keys()
        if member.id == server.owner_id:
            return True
        if roles:
            return not roles.isdisjoint(member.roles)
        return planner.has(server.base(_who(member)), "manage_guild")

    async def _review(self, request: RequestInfo) -> None:
        """Approve a version, or ask for changes."""
        text = str((request.data or {}).get("text") or "").strip()[:2000]
        if request.kind == "changes" and not text:
            raise PikitError("say_why")
        proposal = await store.proposal(request.guild_id, request.proposal_id)
        settings = await store.settings(request.guild_id)
        member = await self._member(request.guild_id, request.actor_id)
        server = await self.read(request.guild_id)
        can = await self._can_review(server, member, settings)
        await store.publish_reviewer(request.guild_id, member.id, can)
        if not can:
            raise PikitError("not_reviewer")
        if member.id == proposal.author_id and not settings.own_approval:
            raise PikitError("own")
        await store.add_review(request, member.display_name, request.kind, text)

    async def _is_approved(
        self, proposal: store.ProposalInfo, server: state.Server, risks: Collection[str]
    ) -> str | None:
        """Check the approvals of the last version. Returns what is missing, if anything is."""
        settings = await store.settings(server.id)
        needed = _needed(settings, risks)
        if not needed:
            return None
        approvals = 0
        asked = False
        for user_id, verdict in (await store.verdicts(proposal)).items():
            if user_id == proposal.author_id and not settings.own_approval:
                continue
            try:
                member = await self._member(server.id, user_id)
            except PikitError:
                continue  # they left
            if await self._can_review(server, member, settings):
                approvals += verdict == "approve"
                asked = asked or verdict == "changes"
        if asked:
            return "changes_asked"
        return "needs_approval" if approvals < needed else None

    async def _manager(self, request: RequestInfo) -> rcrd.Member:
        """Whoever asks for something that does not change the server, if they can manage it."""
        member = await self._member(request.guild_id, request.actor_id)
        async with asyncio.timeout(_TIMEOUT):
            guild = await self.bot.http.fetch_guild(request.guild_id, with_counts=False)
        permissions = 0
        for role in guild.roles:
            if role.id == guild.id or role.id in member.roles:
                permissions |= int(role.permissions)
        if member.id != guild.owner_id and not permissions & _MANAGE_GUILD:
            raise PikitError("no_permission")
        return member

    async def _use(
        self,
        request: RequestInfo,
        title: str,
        operations: Sequence[Operation],
        names: dict[str, Any],
    ) -> None:
        """Create a draft with some changes that were written before."""
        member = await self._manager(request)
        server = await self.read(request.guild_id)
        found = planner.adapt(server, operations, names)
        checks = planner.check(server, found)
        if found and all(item.outcome is Outcome.GONE for item in checks.values()):
            raise PikitError("nothing_here")
        names = names | self._called(server, found)
        await store.propose(request, member.display_name, title, found, names)

    def _when(self, request: RequestInfo) -> datetime:
        """The moment that someone chose, if it can be waited for."""
        try:
            at = datetime.fromisoformat(str((request.data or {}).get("at")))
        except ValueError:
            raise PikitError("time") from None
        now = datetime.now(UTC)
        if at.tzinfo is None or not now < at <= now + _FURTHEST:
            raise PikitError("time")
        return at

    async def _start_scheduled(self, item: store.ScheduleInfo) -> None:
        """Apply something at its time, like if whoever scheduled it did it now."""
        request = store.RequestInfo(
            0,
            item.guild_id,
            item.proposal_id,
            item.actor_id,
            "apply",
            item.edit,
            0,
            item.confirmed,
            {"bypass": item.bypass},
        )
        error = "late"
        if datetime.now(UTC) - item.at <= _LATE:
            try:
                await self._start(request)
                return
            except PikitError as found:
                if found.code == "busy":
                    raise _Busy from None
                error = found.code
        await store.fail_scheduled(item, error)

    async def _compare(self, request: RequestInfo) -> None:
        """Take a snapshot for the editor, and compare the proposal with it if there is one."""
        server = await self.read(request.guild_id)
        await self._save_snapshot(server)
        if request.proposal_id is not None:
            proposal = await store.proposal(request.guild_id, request.proposal_id)
            if proposal.status is not store.Status.APPLYING:
                await self.plan(proposal, server)
        with suppress(PikitError):
            member = await self._member(request.guild_id, request.actor_id)
            settings = await store.settings(request.guild_id)
            can = await self._can_review(server, member, settings)
            await store.publish_reviewer(request.guild_id, member.id, can)

    async def plan(
        self, proposal: store.ProposalInfo, server: state.Server
    ) -> str | None:
        """Save how a proposal compares with the server. Returns why it cannot be applied."""
        plan: dict[str, Any] = {"operations": {}, "names": proposal.names}
        try:
            operations = await self._resolved(proposal, server)
        except PikitError as error:
            problem: str | None = error.code
        else:
            checks, problem = planner.review(server, operations)
            plan = {
                "operations": planner.describe(server, operations, checks),
                # What was deleted is only in the previous ones.
                "names": self._remembered(proposal, server, operations),
                # What an earlier attempt created, by its temporary ID.
                "created": {
                    str(state.to_key(old.target)): str(new.target)
                    for old, new in zip(proposal.read(), operations, strict=True)
                    if old.target != new.target
                },
            }
        await store.save_plan(proposal.id, proposal.edit, {"problem": problem, **plan})
        return problem

    def _remembered(
        self,
        proposal: store.ProposalInfo,
        server: state.Server,
        operations: Sequence[Operation],
    ) -> dict[str, Any]:
        needed = {state.to_key(id) for item in operations for id in item.mentions()}
        old = {id: name for id, name in proposal.names.items() if id in needed}
        return old | self._called(server, operations)

    async def _resolved(
        self, proposal: store.ProposalInfo, server: state.Server
    ) -> list[Operation]:
        """The changes of a proposal, with the IDs of what an earlier attempt created."""
        operations = proposal.read()
        ids = {
            old: new
            for old, new in (await store.created(proposal.id)).items()
            # If it was deleted later, it is created again.
            if new in server.channels
            or new in server.roles
            or new in (server.rules or {})
        }
        return [resolve(item, ids) for item in operations]

    async def _start(self, request: RequestInfo, at: datetime | None = None) -> None:
        """Check everything, and leave the changes ready to be made. Nothing changes here.

        With a date they only wait for it, and then everything is checked again.
        """
        member = await self._member(request.guild_id, request.actor_id)
        async with self._locked(request.guild_id):
            if await store.is_running(request.guild_id):
                raise PikitError("busy")
            proposal = await store.proposal(request.guild_id, request.proposal_id)
            if not proposal.status.can_be_applied or (
                at is not None and not proposal.status.can_be_scheduled
            ):
                raise PikitError("status")
            if proposal.edit != request.edit:
                raise PikitError("edited")
            server = await self.read(request.guild_id)
            await self._save_snapshot(server)
            # What others did until now is saved apart from what is about to change.
            await self.outside.record(server)
            if not await self._look_again(proposal, server) and not request.confirmed:
                raise PikitError("unknown")
            if problem := await self.plan(proposal, server):
                raise PikitError(problem)
            operations = await self._resolved(proposal, server)
            who = _who(member)
            if not planner.allowed(server, who, operations):
                raise PikitError("no_permission")
            if planner.locks_out(server, who, operations):
                raise PikitError("locks_you")
            risks = {r for item in operations if (r := planner.risk(server, item))}
            missing = await self._is_approved(proposal, server, risks)
            # The owner can always go on, or a server without reviewers would be stuck.
            wants = bool((request.data or {}).get("bypass"))
            if missing and not (wants and who.id == server.owner_id):
                raise PikitError(missing)
            if risks & {"administrator", "deletes"} and not request.confirmed:
                raise PikitError("confirm")
            if not await self.bot.switches.is_enabled(request.guild_id, __name__):
                raise PikitError("module_off")
            if at is not None:
                bypass = missing is not None
                await store.schedule(request, member.display_name, at, bypass=bypass)
                return
            done = {
                item.id: planner.read(server, item)
                for item in operations
                if isinstance(item, CreateOperation) and item.target > 0
            }
            await store.start_run(
                request,
                proposal.read(),
                member.display_name,
                done,
                bypassed=missing is not None,
            )

    async def _look_again(
        self, proposal: store.ProposalInfo, server: state.Server
    ) -> bool:
        """Look for what an earlier attempt could have created. Returns if it is known now."""
        known = True
        for run, step in await store.unknown_creations(proposal.id):
            assert isinstance(step.operation, CreateOperation)
            found = await self._look_for(server.id, run, step.operation)
            if found is None:
                known = False
            elif found:
                operation = resolve(step.operation, {step.operation.target: found})
                await store.adopt(
                    run,
                    replace(step, operation=operation),
                    planner.read(server, operation)
                    or {"id": str(found), "digest": "", **step.operation.after},
                    self._called(server, [operation]),
                )
        return known

    # -- applying

    async def _follow(self, run_id: int, guild_id: int) -> None:
        """Go on with what is being applied, also after a restart."""
        async with self._locked(guild_id) as token:
            run = await store.load_run(run_id)
            if run is None:
                return
            late = datetime.now(UTC) - run.started_at > _DEADLINE
            try:
                error = await self._apply(run, token, late=late)
            except (TimeoutError, rcrd.HTTPException) as found:
                if not _is_temporary(found):
                    _log.warning("Could not apply %s: %r", run_id, found)
                    error = "failed"
                elif late:
                    error = "unanswered"
                else:
                    seconds = getattr(found, "retry_after", 0) or _POSTPONE
                    await store.postpone(run_id, min(seconds, 600))
                    return
            except store.LockLost:
                raise
            except Exception:
                if not late:
                    raise  # it is retried
                _log.exception("Could not apply %s", run_id)
                error = "failed"
            await store.finish_run(run, error)
            try:
                await self.outside.record(await self.read(guild_id))
            except (TimeoutError, rcrd.HTTPException) as found:
                # What Pikit did is skipped the next time too.
                _log.warning("Could not look at %s after applying: %r", guild_id, found)

    async def _apply(self, run: RunInfo, token: str, *, late: bool) -> str | None:
        """Make the changes that are left. Returns why it had to stop, if it did."""
        left = [step for step in run.steps if step.is_left]
        if left:
            if not await self.bot.switches.is_enabled(run.guild_id, __name__):
                return "module_off"
            try:
                member = await self._member(run.guild_id, run.actor_id)
            except PikitError as error:
                return error.code
            server = await self.read(run.guild_id)
            operations = [step.operation for step in left]
            checks = planner.check(server, operations)
            for step in left:
                if checks[step.operation.id].is_problem:
                    return await self._fail(run, step, checks[step.operation.id])
            who = _who(member)
            if not planner.allowed(server, who, operations):
                return "no_permission"
            if planner.locks_out(server, server.me, operations):
                return "locks_bot"
            if planner.locks_out(server, who, operations):
                return "locks_you"
            work = _Work(run, server, token, late)
            batches = planner.batches(operations)
            for batch in planner.last_first(server, batches):
                batch = work.resolve(batch)
                # It can be turned off while Discord makes it wait.
                if not await self.bot.switches.is_enabled(run.guild_id, __name__):
                    return "module_off"
                do = {
                    "create": self._create,
                    "edit": self._edit,
                    "sort": self._sort,
                    "delete": self._delete,
                }[batch.action]
                error = await do(work, batch)
                if error:
                    return error
        await self._verify(run)
        return None

    async def _fail(
        self, run: RunInfo, step: store.StepInfo, check: planner.Check
    ) -> str:
        # If it was asked for before, it could have been done and changed again. Nobody knows.
        status = "unknown" if step.status == "running" else "failed"
        await store.mark_step(run, step.position, check.outcome.value, status)
        return check.outcome.value

    async def _look_for(
        self, guild_id: int, run: RunInfo, operation: Operation
    ) -> int | None:
        """Look in the audit log for what a change created.

        Returns 0 if it was not created, or ``None`` if it cannot be known.
        """
        assert self.bot.user is not None
        action = {
            "role": rcrd.AuditLogAction.ROLE_CREATE,
            "channel": rcrd.AuditLogAction.CHANNEL_CREATE,
            "rule": rcrd.AuditLogAction.AUTO_MODERATION_RULE_CREATE,
        }[operation.type]
        try:
            async with asyncio.timeout(_TIMEOUT):
                guild = await self.bot.http.fetch_guild(guild_id, with_counts=False)
                log = await guild.fetch_audit_log(
                    user_id=self.bot.user.id, action_type=action, limit=100
                )
        except rcrd.HTTPException as error:
            if _is_temporary(error):
                raise
            return None  # it is not allowed to read it
        mark = _mark(run, operation)
        for entry in log.entries:
            if entry.reason and entry.reason.startswith((f"{mark},", f"{mark} ")):
                return entry.target_id
        # It keeps 45 days, and only the last ones were read.
        is_old = datetime.now(UTC) - run.started_at > timedelta(days=40)
        return None if is_old or len(log.entries) >= 100 else 0

    async def _create(self, work: _Work, batch: Batch) -> str | None:
        """Create something with everything that it needs, with a single request.

        It is never asked for twice: if there was no answer, it is looked for in the audit log.
        """
        operation = batch.operations[0]
        assert isinstance(operation, CreateOperation)
        temporary = operation.target
        guild_id = work.server.id
        made: Any = None
        if work.step(operation).status == "running":
            for _ in range(_LOOKS):
                if found := await self._look_for(guild_id, work.run, operation):
                    made = await self._fetch(guild_id, operation.type, found)
                    break
                await asyncio.sleep(_LOOK_GAP)
            if made is None:
                position = work.step(operation).position
                await store.mark_step(work.run, position, "unknown", "unknown")
                return "unknown"
        elif work.late:
            return "unanswered"
        wanted = planner.with_new(work.server, batch.operations)
        settings = [i for i in batch.operations if isinstance(i, SetOperation)]
        changed = [item for item in settings if item.subject is not None]
        channel = None
        if operation.type == "channel":
            channel = planner.with_overwrites(wanted.channels[temporary], changed)
        if made is None:
            await work.begin(batch.operations)

            async def ask() -> None:
                nonlocal made
                guild = await self.bot.http.fetch_guild(guild_id, with_counts=False)
                reason = work.reason(batch.operations)
                if operation.type == "rule":
                    new = (wanted.rules or {})[temporary]
                    sent = guild_settings.rule_creation(new, settings)
                    created = guild.create_auto_moderation_rule(**sent, reason=reason)
                    made = cast("Any", await created)
                    return
                if channel is None:
                    # Without them, Discord gives it the permissions of @everyone.
                    sent: dict[str, Any] = {"name": operation.name, "permissions": 0}
                    sent |= _role_changes(wanted.roles[temporary], settings)
                    made = cast("Any", await guild.create_role(**sent, reason=reason))
                    return
                sent = _creation(operation, channel, settings)
                if not operation.synced or changed:
                    sent["permission_overwrites"] = _overwrites(channel)
                made = cast("Any", await guild.create_channel(**sent, reason=reason))

            if error := await self._ask(work, batch.operations, ask):
                return error
        if channel is not None and (
            rest := _missing(operation, channel, made, settings)
        ):

            async def finish() -> None:
                nonlocal made
                made = await made.edit(**rest, reason=work.reason(batch.operations))

            if error := await self._ask(work, batch.operations, finish):
                return error
        work.ids[temporary] = made.id
        work.server = _with(work.server, operation.type, made)
        operations = work.resolve(batch).operations
        names = self._called(work.server, operations)
        return await self._finish(work, operations, names)

    async def _fetch(self, guild_id: int, kind: str, id: int) -> Any:
        """What Discord has now, or ``None`` if it does not exist."""
        try:
            async with asyncio.timeout(_TIMEOUT):
                if kind == "role":
                    return await self.bot.http.fetch_role(guild_id, id)
                if kind == "channel":
                    return await self.bot.http.fetch_channel(id)
                guild = await self.bot.http.fetch_guild(guild_id, with_counts=False)
                if kind == "rule":
                    return await guild.fetch_auto_moderation_rule(id)
                if kind == "onboarding":
                    return await guild.fetch_onboarding()
                return guild
        except rcrd.NotFound:
            return None

    async def _delete(self, work: _Work, batch: Batch) -> str | None:
        """Delete something, after saving how it was."""
        [operation] = batch.operations
        if not work.is_fresh:
            # What is saved to undo it has the places and the permissions in other channels.
            work.server = await self.read(work.server.id)
            work.is_fresh = True
        target = operation.target
        found = await self._fetch(work.server.id, operation.type, target)
        names = self._called(work.server, [operation])
        if found is not None:
            work.server = _with(work.server, operation.type, found)
            check = planner.check(work.server, [operation])[operation.id]
            if check.is_problem:
                return await self._fail(work.run, work.step(operation), check)
            if work.late:
                return "unanswered"
            await work.begin([operation])

            async def ask() -> None:
                with suppress(rcrd.NotFound):  # someone else did it at the same time
                    await found.delete(reason=work.reason([operation]))

            if error := await self._ask(work, [operation], ask):
                return error
        without = {
            "role": work.server.without_role,
            "channel": work.server.without_channel,
            "rule": work.server.without_rule,
        }[operation.type]
        work.server = without(target)
        await store.finish_steps(work.run, [(work.step(operation), None)], names)
        return None

    async def _edit(self, work: _Work, batch: Batch) -> str | None:
        """Make every change of something, with a single request.

        The order of a channel is changed later, and here it only gets to its category.
        """
        target = batch.target
        assert target is not None
        original = await self._fetch(work.server.id, batch.kind, target)
        if original is None:
            return await self._fail(
                work.run, work.step(batch.operations[0]), planner.Check(Outcome.GONE)
            )
        work.server = _with(work.server, batch.kind, original)
        server = work.server
        done, left, moves = [], [], []
        for item in batch.operations:
            if isinstance(item, MoveOperation):
                parent = server.channels[target].parent_id
                if parent == item.after.parent:
                    continue
                if parent != item.before.parent:
                    check = planner.Check(Outcome.CONFLICT)
                    return await self._fail(work.run, work.step(item), check)
                moves.append(item)
                continue
            assert isinstance(item, SetOperation)
            found = planner.compare(server, item)
            if found.outcome is Outcome.DONE:
                # Someone else did it, or the bot stopped before saving that it had done it.
                done.append((work.step(item), found.current))
            elif found.is_problem:
                return await self._fail(work.run, work.step(item), found)
            else:
                left.append(item)
        names = self._called(server, batch.operations)
        await store.finish_steps(work.run, done, names)
        if not left and not moves:
            return None
        if work.late:
            return "unanswered"
        await work.begin([*left, *moves])

        async def ask() -> None:
            reason = work.reason([*left, *moves])
            edit = getattr(original, "edit", None)  # the onboarding does not have it
            match batch.kind:
                case "role":
                    sent = _role_changes(server.roles[target], left)
                case "rule":
                    current = (server.rules or {})[target]
                    sent = guild_settings.rule_changes(current, left)
                case "server":
                    sent = guild_settings.server_changes(original, left)
                case "onboarding":
                    guild = await self.bot.http.fetch_guild(
                        work.server.id, with_counts=False
                    )
                    edit = guild.edit_onboarding
                    now = server.onboarding or {}
                    sent = guild_settings.onboarding_changes(now, left)
                case _:
                    now = server.channels[target]
                    sent = _channel_changes(original, now, [*left, *moves])
            changed = await cast("Any", edit)(**sent, reason=reason)
            work.server = _with(work.server, batch.kind, changed)

        if error := await self._ask(work, [*left, *moves], ask):
            return error
        return await self._finish(work, left, names)

    async def _sort(self, work: _Work, batch: Batch) -> str | None:
        """Put the roles or the channels in order, all of them with a single request."""
        work.server = await self.read(work.server.id)
        checks = planner.check(work.server, batch.operations)
        for item in batch.operations:
            if checks[item.id].is_problem:
                return await self._fail(work.run, work.step(item), checks[item.id])
        names = self._called(work.server, batch.operations)
        kind = batch.operations[0].type
        rows = planner.positions(work.server, kind, batch.operations)
        # They are all done together, so none of them is until the order is the right one.
        if any(checks[id].outcome is Outcome.READY for id in checks) and rows:
            if work.late:
                return "unanswered"
            await work.begin(batch.operations)

            async def ask() -> None:
                guild = await self.bot.http.fetch_guild(
                    work.server.id, with_counts=False
                )
                reason = work.reason(batch.operations)
                if kind == "role":
                    await guild.edit_role_positions(
                        [{"id": id, "position": number} for id, number in rows],
                        reason=reason,
                    )
                else:
                    await guild.edit_channel_positions(
                        [{"id": id, "position": number} for id, number in rows],
                        reason=reason,
                    )

            if error := await self._ask(work, batch.operations, ask):
                return error
            work.server = await self.read(work.server.id)
            checks = planner.check(work.server, batch.operations)
            if any(item.outcome is not Outcome.DONE for item in checks.values()):
                for item in batch.operations:
                    position = work.step(item).position
                    await store.mark_step(work.run, position, "rejected", "unknown")
                return "rejected"
        return await self._finish(work, batch.operations, names)

    async def _ask(
        self,
        work: _Work,
        operations: Sequence[Operation],
        request: Callable[[], Awaitable[None]],
    ) -> str | None:
        """Make a request that changes something. Returns why Discord rejected it, if it did."""
        try:
            async with asyncio.timeout(_TIMEOUT):
                await request()
        except rcrd.HTTPException as error:
            if _is_temporary(error):
                raise
            _log.warning("Discord rejected a change of run %s: %r", work.run.id, error)
            code = {403: "locked", 404: "gone"}.get(error.status or 0, "rejected")
            for item in operations:
                position = work.step(item).position
                await store.mark_step(work.run, position, code, "failed")
            return code
        return None

    async def _finish(
        self, work: _Work, operations: Sequence[Operation], names: dict[str, Any]
    ) -> str | None:
        """Save what there is in Discord after changing it."""
        done, ignored = [], []
        for item in operations:
            value = planner.read(work.server, item)
            if (
                not isinstance(item, SetOperation)
                or is_rewritten(item.path)
                or same(item.path, value, item.after)
            ):
                done.append((work.step(item), value))
            else:
                ignored.append(work.step(item))
        await store.finish_steps(work.run, done, names)
        for step in ignored:
            await store.mark_step(work.run, step.position, "rejected", "failed")
        return "rejected" if ignored else None

    async def _verify(self, run: RunInfo) -> None:
        """Look at the server again, to tell if something is not as it was left."""
        server = await self.read(run.guild_id)
        saved = await store.load_run(run.id)
        for step in saved.steps if saved is not None else ():
            if to_json(planner.read(server, step.operation)) != step.result:
                await store.mark_step(run, step.position, "changed_after")
        await self._save_snapshot(server)


@dataclass(slots=True)
class _Work:
    """What is being applied, with the last thing that is known about the server."""

    run: RunInfo
    server: state.Server
    token: str
    late: bool
    is_fresh: bool = False
    """Whether everything was read after the last change that could move other things."""
    ids: dict[int, int] = field(default_factory=dict)
    """The real IDs of what has been created, by the temporary ones."""

    def step(self, operation: Operation) -> store.StepInfo:
        found = next(s for s in self.run.steps if s.operation.id == operation.id)
        return replace(found, operation=operation)

    def resolve(self, batch: Batch) -> Batch:
        """Use the real IDs of what has been created."""
        found = tuple(resolve(item, self.ids) for item in batch.operations)
        return replace(batch, operations=found)

    def reason(self, operations: Sequence[Operation]) -> str:
        """What the audit log of Discord says. It starts with something that identifies the change."""
        text = ", ".join(
            (_mark(self.run, operations[0]), *(item.id for item in operations[1:10]))
        )
        if len(operations) > 10:
            text += f" and {len(operations) - 10} more"
        return f"{text} ({self.run.actor_name})"

    async def begin(self, operations: Sequence[Operation]) -> None:
        await store.start_steps(
            self.run,
            [(self.step(item), planner.read(self.server, item)) for item in operations],
            self.token,
            _LOCK,
        )
