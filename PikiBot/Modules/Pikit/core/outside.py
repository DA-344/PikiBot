"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Notices what people change directly in Discord. The events only say that something happened: what
# has changed is worked out when they stop arriving, by comparing the server with how it was.
from __future__ import annotations

import logging
import random
from collections import deque
from collections.abc import Collection
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any

import rcrd

from . import planner, state, store
from .operations import SetOperation
from .planner import Difference

if TYPE_CHECKING:
    from .runtime import Pikit

__all__ = ("Outside", "who_did")

_log = logging.getLogger(__name__)

_QUIET = 5
"""Seconds without events to look at what has changed."""
_LONGEST = 60
"""Seconds that it can wait if the events do not stop."""
_START = 60
"""The servers are looked at little by little during these seconds, after connecting."""
_MAX_CLUES = 500

_Action = rcrd.AuditLogAction
_KEYS = {
    "slowmode": ("rate_limit_per_user",),
    "thread_slowmode": ("default_thread_rate_limit_per_user",),
    "archive_after": ("default_auto_archive_duration",),
    "region": ("rtc_region",),
    "video_quality": ("video_quality_mode",),
    "kind": ("type",),
    "tags": ("available_tags",),
    "reaction": ("default_reaction_emoji",),
    "require_tag": ("flags",),
    "sort_order": ("default_sort_order",),
    "layout": ("default_forum_layout",),
    "colors": ("color", "colors"),
    "icon": ("icon_hash", "unicode_emoji"),
    "verification": ("verification_level",),
    "notifications": ("default_message_notifications",),
    "media_filter": ("explicit_content_filter",),
    "afk_channel": ("afk_channel_id",),
    "system_channel": ("system_channel_id",),
    "welcome": ("system_channel_flags",),
    "welcome_replies": ("system_channel_flags",),
    "boosts": ("system_channel_flags",),
    "tips": ("system_channel_flags",),
    "progress_bar": ("premium_progress_bar_enabled",),
    "rules_channel": ("rules_channel_id",),
    "updates_channel": ("public_updates_channel_id",),
    "safety_channel": ("safety_alerts_channel_id",),
    "locale": ("preferred_locale",),
}
"""How the audit log calls what does not have the same name here."""


_RULE = frozenset(
    {
        int(_Action.AUTO_MODERATION_RULE_CREATE),
        int(_Action.AUTO_MODERATION_RULE_UPDATE),
        int(_Action.AUTO_MODERATION_RULE_DELETE),
    }
)
_ONBOARDING = frozenset({163, 164, 165, 166, 167})
"""Everything about the onboarding and its questions."""
_NOT_CACHED = ("rules", "onboarding")
"""What the cache of the bot does not have, so it is only read when an event is about it."""


@dataclass(frozen=True, slots=True)
class Clue:
    """What matters of an entry of the audit log."""

    user_id: int
    action: int
    target_id: int
    keys: frozenset[str]
    subject: int | None


def _clue(entry: rcrd.AuditLogEntry) -> Clue | None:
    action, target_id = int(entry.action_type), entry.target_id
    if action in _ONBOARDING or action == int(_Action.GUILD_UPDATE):
        target_id = entry.guild_id
    if entry.user_id is None or target_id is None:
        return None
    options = entry.options
    subject = options.id if options is not None else None
    return Clue(
        entry.user_id,
        action,
        target_id,
        frozenset(change.key for change in entry.changes),
        None if subject is None else int(subject),
    )


def who_did(change: Difference, clues: Collection[Clue]) -> int | None:
    """Who made a change, or ``None`` unless the audit log makes it certain."""
    is_role = change.type == "role"
    subject = None
    keys: Collection[str] | None = None
    if change.type == "onboarding":
        return _only(change, clues, _ONBOARDING)
    if change.type == "rule":
        # Nobody else touched the rule, so it does not matter how Discord calls each setting.
        return _only(change, clues, _RULE)
    if change.type == "server":
        actions = {_Action.GUILD_UPDATE}
        keys = _KEYS.get(change.path, (change.path,))
    elif change.path == "create":
        actions = {_Action.ROLE_CREATE if is_role else _Action.CHANNEL_CREATE}
    elif change.path == "delete":
        actions = {_Action.ROLE_DELETE if is_role else _Action.CHANNEL_DELETE}
    elif change.path == "place":
        actions = {
            _Action.ROLE_POSITION_UPDATE if is_role else _Action.CHANNEL_POSITION_UPDATE
        }
    elif change.path.startswith("overwrites."):
        subject = int(change.path.split(".")[1])
        actions = {
            _Action.CHANNEL_OVERWRITE_CREATE,
            _Action.CHANNEL_OVERWRITE_UPDATE,
            _Action.CHANNEL_OVERWRITE_DELETE,
        }
    else:
        actions = {_Action.ROLE_UPDATE if is_role else _Action.CHANNEL_UPDATE}
        name = change.path.partition(".")[0]
        keys = _KEYS.get(name, (name,))
    return _only(change, clues, {int(action) for action in actions}, subject, keys)


def _only(
    change: Difference,
    clues: Collection[Clue],
    wanted: Collection[int],
    subject: int | None = None,
    keys: Collection[str] | None = None,
) -> int | None:
    people = {
        clue.user_id
        for clue in clues
        if clue.target_id == change.target
        and clue.action in wanted
        and (subject is None or clue.subject == subject)
        and (keys is None or not clue.keys.isdisjoint(keys))
    }
    # With two people, either of them could have left it like this.
    return people.pop() if len(people) == 1 else None


@dataclass(slots=True)
class _Pending:
    first: float
    last: float
    is_deep: bool = False
    """Whether something that is not in the cache could have changed."""
    clues: deque[Clue] = field(default_factory=lambda: deque(maxlen=_MAX_CLUES))

    @property
    def due(self) -> float:
        return min(self.last + _QUIET, self.first + _LONGEST)


class Outside:
    """Keeps the history of what was changed without Pikit.

    A burst of events in a server is one comparison and one transaction, however long it is.
    """

    def __init__(self, pikit: Pikit) -> None:
        self.pikit = pikit
        self._pending: dict[int, _Pending] = {}

    def connected(self, guild_id: int) -> None:
        """Look at a server later, as it could have changed while the bot was not there."""
        moment = monotonic() + random.uniform(0, _START)
        self._pending.setdefault(guild_id, _Pending(moment, moment))

    def touched(
        self, guild_id: int, clue: Clue | None = None, *, deep: bool = False
    ) -> None:
        now = monotonic()
        found = self._pending.get(guild_id)
        if found is None:
            found = self._pending[guild_id] = _Pending(now, now)
            self.pikit.wake()
        found.first, found.last = min(found.first, now), max(now, found.last)
        found.is_deep = found.is_deep or deep
        if clue is not None:
            found.clues.append(clue)

    def entry(self, entry: rcrd.AuditLogEntry) -> None:
        clue = _clue(entry)
        if entry.guild_id is not None and clue is not None:
            if clue.action in _INTERESTING:
                deep = clue.action in _RULE | _ONBOARDING
                self.touched(entry.guild_id, clue, deep=deep)

    def left(self, guild_id: int) -> None:
        self._pending.pop(guild_id, None)

    def due(self) -> tuple[list[int], float]:
        """The servers to look at now, and the seconds until the next one."""
        now = monotonic()
        ready = [id for id, item in self._pending.items() if item.due <= now]
        later = [item.due - now for item in self._pending.values() if item.due > now]
        return ready, min(later, default=float("inf"))

    async def forget(self, guild_id: int) -> None:
        """Stop comparing a server. What changes until it starts again is not known."""
        self._pending.pop(guild_id, None)
        await store.forget_baseline(guild_id)

    async def look(self, guild_id: int) -> None:
        """See what has changed in a server, while its lock is held."""
        pending = self._pending.pop(guild_id, None)
        if pending is None:
            return
        try:
            if not (await store.settings(guild_id)).history:
                await self.forget(guild_id)
                return
            server = self.pikit.cached(guild_id)
            if server is not None and not pending.is_deep:
                data = await store.baseline(guild_id)
                now = state.dump_server(server)
                if data is not None and all(
                    data.get(key) == value
                    for key, value in now.items()
                    if key not in _NOT_CACHED
                ):
                    return  # it was undone, or it was something else
            # The cache could be behind, and the history cannot be wrong.
            await self.record(await self.pikit.read(guild_id), pending.clues)
        except BaseException:
            found = self._pending.setdefault(guild_id, pending)
            if found is not pending:
                found.clues.extendleft(reversed(pending.clues))
                found.is_deep = found.is_deep or pending.is_deep
            raise

    async def record(
        self, server: state.Server, clues: Collection[Clue] | None = None
    ) -> None:
        """Save what has changed since the last time, except for what Pikit did."""
        if clues is None:
            pending = self._pending.get(server.id)
            clues = pending.clues if pending is not None else ()
        found = await store.baseline_with_changes(server.id)
        data = state.dump_server(server)
        if found is None:
            if (await store.settings(server.id)).history:
                await store.save_baseline(server.id, data)
            return
        old_data, ours = found
        if old_data == data:
            return
        old = state.load_server(old_data, server)
        changes = [
            item
            for item in planner.differences(old, server)
            if not _is_ours(item, ours)
        ]
        entries = []
        for item in changes[: store.MAX_ENTRIES]:
            user_id = who_did(item, clues)
            name = "" if user_id is None else await self.pikit.name_of(server, user_id)
            entries.append(
                {
                    "actor_id": user_id,
                    "actor_name": name[:100],
                    "type": item.type,
                    "target_id": item.target,
                    "path": item.path,
                    "before": item.before,
                    "after": item.after,
                    "names": _names(item, old, server) | self.pikit.names_in(item.path),
                }
            )
        await store.save_baseline(server.id, data, entries)
        if changes:
            await self._warn(server, changes)

    async def _warn(self, server: state.Server, changes: list[Difference]) -> None:
        """Compare again the open proposals that are about something that has changed."""
        changed = {item.target for item in changes}
        for proposal in await store.open_proposals(server.id):
            if proposal.status is store.Status.APPLYING:
                continue
            if changed & proposal.mentions():
                await self.pikit.plan(proposal, server)


def _is_ours(change: Difference, ours: Collection[tuple[str, int, str]]) -> bool:
    if (change.type, change.target, change.path) in ours:
        return True
    if any((change.type, change.target, path) in ours for path in ("create", "delete")):
        return True
    if change.path == "place":
        # Moving, creating or deleting something can change where Discord puts the rest.
        moving = ("place", "create", "delete")
        return any(kind == change.type and path in moving for kind, _, path in ours)
    return False


def _names(
    change: Difference, old: state.Server, new: state.Server
) -> dict[str, list[Any]]:
    """How everything that a change mentions is called, with what it is."""
    ids = {change.target}
    if change.type in ("server", "rule", "onboarding"):
        if change.path in ("create", "delete"):
            ids = {change.target}
        else:
            values = change.before, change.after
            found_in = SetOperation(
                "", change.type, change.target, change.path, *values
            )
            ids = found_in.mentions()
    elif change.path == "place":
        ids |= {
            int(id) for id in (*change.before.values(), *change.after.values()) if id
        }
    elif change.path == "create" and change.after.get("parent"):
        ids.add(int(change.after["parent"]))
    elif change.path.startswith("overwrites."):
        ids.add(int(change.path.split(".")[1]))
    found: dict[str, list[Any]] = {}
    for id in ids:
        for server in (new, old):
            if id in server.channels:
                channel = server.channels[id]
                found[str(id)] = [channel.name, channel.type]
                break
            if id in server.roles:
                found[str(id)] = [server.roles[id].name, "role"]
                break
            if id in (server.rules or {}):
                found[str(id)] = [(server.rules or {})[id].name, "rule"]
                break
    return found


_INTERESTING = {
    int(action)
    for action in (
        _Action.CHANNEL_CREATE,
        _Action.CHANNEL_UPDATE,
        _Action.CHANNEL_DELETE,
        _Action.CHANNEL_POSITION_UPDATE,
        _Action.CHANNEL_OVERWRITE_CREATE,
        _Action.CHANNEL_OVERWRITE_UPDATE,
        _Action.CHANNEL_OVERWRITE_DELETE,
        _Action.ROLE_CREATE,
        _Action.ROLE_UPDATE,
        _Action.ROLE_DELETE,
        _Action.ROLE_POSITION_UPDATE,
        _Action.GUILD_UPDATE,
        *_RULE,
        *_ONBOARDING,
    )
}
