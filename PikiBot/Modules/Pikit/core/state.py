"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The state of a server, and who can do what in it. Nothing here knows about rcrd or the database.
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from hashlib import md5
from typing import Any

from .permissions import has

__all__ = (
    "CHANNEL_DEFAULTS",
    "CHANNEL_TYPES",
    "REFERENCES",
    "ROLE_DEFAULTS",
    "RULE_DEFAULTS",
    "RULE_TYPES",
    "Channel",
    "Overwrite",
    "Place",
    "Role",
    "Rule",
    "Server",
    "Who",
    "digest",
    "dump_server",
    "from_key",
    "load_server",
    "swap",
    "to_key",
)

ADMINISTRATOR = 1 << 3
MANAGE_CHANNELS = 1 << 4
VIEW_CHANNEL = 1 << 10
READ_MESSAGE_HISTORY = 1 << 16
CONNECT = 1 << 20

TEXT, VOICE, CATEGORY, ANNOUNCEMENT, STAGE, FORUM, MEDIA = 0, 2, 4, 5, 13, 15, 16
CHANNEL_TYPES = frozenset({TEXT, VOICE, CATEGORY, ANNOUNCEMENT, STAGE, FORUM, MEDIA})
_EVERYTHING = (1 << 64) - 1

MAX_CHANNELS, MAX_IN_CATEGORY, MAX_ROLES = 500, 50, 250
"""The limits of Discord. The one of the roles includes @everyone."""

CHANNEL_DEFAULTS: dict[str, Any] = {
    "topic": "",
    "nsfw": False,
    "slowmode": 0,
    "thread_slowmode": 0,
    "archive_after": 1440,
    "bitrate": 64000,
    "user_limit": 0,
    "video_quality": 1,
    "region": None,
    "tags": [],
    "reaction": "",
    "require_tag": False,
    "sort_order": None,
    "layout": 0,
}
"""How a new channel is, and what Discord means when it leaves something out."""
ROLE_DEFAULTS: dict[str, Any] = {
    "colors": "",
    "icon": "",
    "hoist": False,
    "mentionable": False,
}

KEYWORDS, SPAM, PRESETS, MENTIONS, PROFILES = 1, 3, 4, 5, 6
RULE_TYPES = {KEYWORDS: 6, SPAM: 1, PRESETS: 1, MENTIONS: 1, PROFILES: 1}
"""What an AutoMod rule can look for, with how many of them there can be."""
RULE_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "words": [],
    "patterns": [],
    "presets": [1, 2, 3],
    "allowed": [],
    "mention_limit": 20,
    "raids": False,
    "block": True,
    "message": "",
    "alert": None,
    "timeout": 0,
    "exempt_roles": [],
    "exempt_channels": [],
}
REFERENCES: dict[tuple[str, str], str] = {
    ("server", "afk_channel"): "channel",
    ("server", "system_channel"): "channel",
    ("server", "rules_channel"): "channel",
    ("server", "updates_channel"): "channel",
    ("server", "safety_channel"): "channel",
    ("rule", "alert"): "channel",
    ("rule", "exempt_roles"): "role",
    ("rule", "exempt_channels"): "channel",
    ("onboarding", "channels"): "channel",
}
"""The settings whose value is another thing, or a list of them. The questions have some inside too."""

type Lane = tuple[str, int | None]


def to_key(id: int | None) -> str | None:
    """An ID as it is saved. The things that do not exist yet have negative ones, such as ``new:1``."""
    if id is None:
        return None
    return str(id) if id > 0 else f"new:{-id}"


def from_key(key: str) -> int:
    return -int(key[4:]) if key.startswith("new:") else int(key)


def swap(
    type: str, path: str, value: Any, change: Callable[[str, int], int | None]
) -> Any:
    """Replace the channels and the roles that a value mentions, or take them out with ``None``."""

    def one(kind: str, key: str) -> str | None:
        return to_key(change(kind, from_key(key)))

    def many(kind: str, keys: list[str]) -> list[str]:
        return [new for key in keys if (new := one(kind, key)) is not None]

    if (type, path) == ("onboarding", "questions"):
        return [
            {
                **question,
                "answers": [
                    {
                        **answer,
                        "roles": many("role", answer["roles"]),
                        "channels": many("channel", answer["channels"]),
                    }
                    for answer in question["answers"]
                ],
            }
            for question in value
        ]
    kind = REFERENCES.get((type, path))
    if kind is None or value is None:
        return value
    return many(kind, value) if isinstance(value, list) else one(kind, value)


@dataclass(frozen=True, slots=True)
class Overwrite:
    allow: int
    deny: int
    is_member: bool = False


@dataclass(frozen=True, slots=True)
class Place:
    """Where something is. It has no number, because those change when other things are moved."""

    parent: int | None
    """The category. Roles and categories do not have one."""
    after: int | None
    """What goes right before it, or ``None`` if it is the first one."""

    def to_dict(self) -> dict[str, str | None]:
        return {
            "parent": to_key(self.parent),
            "after": to_key(self.after),
        }


@dataclass(frozen=True, slots=True)
class Role:
    id: int
    permissions: int
    name: str = ""
    position: int = 0
    managed: bool = False
    settings: Mapping[str, Any] = field(default_factory=dict)
    """What can be changed, apart from the name and the permissions, by its path."""

    @property
    def rank(self) -> tuple[int, int]:
        """The higher, the more powerful. With the same position, the oldest one goes first."""
        # The ones that do not exist yet go after the rest, in the order of their temporary IDs.
        return self.position, -self.id if self.id > 0 else self.id


@dataclass(frozen=True, slots=True)
class Channel:
    id: int
    name: str
    type: int
    parent_id: int | None = None
    position: int = 0
    overwrites: Mapping[int, Overwrite] = field(default_factory=dict)
    """By the ID of the role or of the member."""
    settings: Mapping[str, Any] = field(default_factory=dict)
    """What can be changed, apart from the name, by its path."""

    @property
    def lane(self) -> Lane:
        """The list where it is sorted. Discord always shows voice channels after the other ones."""
        if self.type == CATEGORY:
            return "category", None
        return "voice" if self.type in (VOICE, STAGE) else "text", self.parent_id


@dataclass(frozen=True, slots=True)
class Rule:
    """A rule of AutoMod."""

    id: int
    name: str
    kind: int
    """What it looks for, which cannot be changed."""
    settings: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Who:
    """A member, with what matters to know what they can do."""

    id: int
    roles: frozenset[int] = frozenset()
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class Server:
    id: int
    owner_id: int
    roles: Mapping[int, Role]
    channels: Mapping[int, Channel]
    me: Who
    max_bitrate: int = 96000
    features: frozenset[str] = frozenset()
    """What the server has unlocked, as Discord calls it."""
    emojis: Mapping[int, str] = field(default_factory=dict)
    needed: frozenset[int] = frozenset()
    """The channels that Discord does not allow to delete, because a community needs them."""
    name: str = ""
    settings: Mapping[str, Any] = field(default_factory=dict)
    rules: Mapping[int, Rule] | None = None
    """The ones of AutoMod, or ``None`` if they could not be read."""
    onboarding: Mapping[str, Any] | None = None
    """Its settings, or ``None`` if the server does not have it or it could not be read."""

    # -- changing it, only here

    def with_rule(self, rule: Rule) -> Server:
        return replace(self, rules={**(self.rules or {}), rule.id: rule})

    def without_rule(self, rule_id: int) -> Server:
        rules = {id: item for id, item in (self.rules or {}).items() if id != rule_id}
        return replace(self, rules=rules)

    def without_mentions(self, kind: str, id: int) -> Server:
        """Take a channel or a role out of the settings, as Discord does when it is deleted."""

        def clean(type: str, settings: Mapping[str, Any]) -> dict[str, Any]:
            def keep(what: str, other: int) -> int | None:
                return None if (what, other) == (kind, id) else other

            return {
                path: swap(type, path, value, keep) for path, value in settings.items()
            }

        return replace(
            self,
            settings=clean("server", self.settings),
            rules=None
            if self.rules is None
            else {
                key: replace(item, settings=clean("rule", item.settings))
                for key, item in self.rules.items()
            },
            onboarding=self.onboarding and clean("onboarding", self.onboarding),
        )

    def with_channel(self, channel: Channel) -> Server:
        return replace(self, channels={**self.channels, channel.id: channel})

    def without_channel(self, channel_id: int) -> Server:
        """Delete a channel. The ones of a category stay, without it."""
        left = {
            id: replace(item, parent_id=None) if item.parent_id == channel_id else item
            for id, item in self.channels.items()
            if id != channel_id
        }
        return replace(self, channels=left).without_mentions("channel", channel_id)

    def without_role(self, role_id: int) -> Server:
        """Delete a role, with its permissions in every channel."""
        channels = {
            id: replace(
                item,
                overwrites={i: o for i, o in item.overwrites.items() if i != role_id},
            )
            if role_id in item.overwrites
            else item
            for id, item in self.channels.items()
        }
        roles = {id: item for id, item in self.roles.items() if id != role_id}
        found = replace(self, roles=roles, channels=channels)
        return found.without_mentions("role", role_id)

    def with_role(self, role: Role) -> Server:
        return replace(self, roles={**self.roles, role.id: role})

    # -- order

    def lanes(self) -> dict[Lane, list[int]]:
        """The channels of each list, in order."""
        found: dict[Lane, list[int]] = {}
        for item in sorted(self.channels.values(), key=lambda c: (c.position, c.id)):
            if item.type in CHANNEL_TYPES:
                found.setdefault(item.lane, []).append(item.id)
        return found

    def ranking(self) -> list[int]:
        """The roles from the highest one, without @everyone."""
        found = sorted(self.roles.values(), key=lambda role: role.rank, reverse=True)
        return [role.id for role in found if role.id != self.id]

    # -- permissions

    def base(self, who: Who) -> int:
        """What someone can do in the server, without looking at any channel."""
        if who.id == self.owner_id:
            return _EVERYTHING
        found = 0
        # The ID of the @everyone role is the one of the server.
        for role_id in (self.id, *who.roles):
            if role_id in self.roles:
                found |= self.roles[role_id].permissions
        if found & ADMINISTRATOR:
            return _EVERYTHING
        if who.timed_out:
            found &= VIEW_CHANNEL | READ_MESSAGE_HISTORY
        return found

    def permissions(self, who: Who, channel: Channel) -> int:
        """What someone can do in a channel, worked out like Discord does."""
        found = self.base(who)
        if found == _EVERYTHING:
            return found
        nothing = Overwrite(0, 0)
        everyone = channel.overwrites.get(self.id, nothing)
        found = found & ~everyone.deny | everyone.allow
        allow = deny = 0
        for role_id in who.roles - {self.id}:
            if role_id in self.roles:
                overwrite = channel.overwrites.get(role_id, nothing)
                allow |= overwrite.allow
                deny |= overwrite.deny
        found = found & ~deny | allow
        personal = channel.overwrites.get(who.id, nothing)
        found = found & ~personal.deny | personal.allow
        if who.timed_out:
            found &= VIEW_CHANNEL | READ_MESSAGE_HISTORY
        return found

    def outranks(self, who: Who, role: Role, *, or_equal: bool = False) -> bool:
        """Whether a role is below the highest one of someone."""
        if who.id == self.owner_id:
            return True
        own = [self.roles[i].rank for i in who.roles if i in self.roles]
        top = max(own, default=(0, 0))
        return role.rank < top or (or_equal and role.rank == top)

    def can_edit(self, who: Who, channel: Channel) -> bool:
        """Whether someone could edit a channel by themselves in Discord."""
        found = self.permissions(who, channel)
        return has(found, "manage_channels", *needed_to_enter(channel))


def needed_to_enter(channel: Channel) -> tuple[str, ...]:
    if channel.type in (VOICE, STAGE):
        return "view_channel", "connect"
    return ("view_channel",)


def digest(item: Channel | Role | Rule) -> str:
    """It changes when something of a channel, a role or a rule does, except for its place."""
    data: list[Any] = [item.name, sorted(item.settings.items(), key=lambda p: p[0])]
    if isinstance(item, Role):
        data.append(item.permissions)
    elif isinstance(item, Channel):
        data.append(item.type)
        data.append(sorted((i, o.allow, o.deny) for i, o in item.overwrites.items()))
    return md5(json.dumps(data).encode(), usedforsecurity=False).hexdigest()


def dump_server(server: Server) -> dict[str, Any]:
    """What has to be remembered to know later what has changed."""
    return {
        "roles": [
            [
                str(item.id),
                item.name,
                str(item.permissions),
                item.position,
                item.managed,
                dict(item.settings),
            ]
            for item in sorted(server.roles.values(), key=lambda item: item.id)
        ],
        "channels": [
            [
                str(item.id),
                item.name,
                item.type,
                None if item.parent_id is None else str(item.parent_id),
                item.position,
                [
                    [str(id), str(found.allow), str(found.deny), found.is_member]
                    for id, found in sorted(item.overwrites.items())
                ],
                dict(item.settings),
            ]
            for item in sorted(server.channels.values(), key=lambda item: item.id)
        ],
        "server": [server.name, dict(server.settings)],
        "rules": None
        if server.rules is None
        else [
            [str(item.id), item.name, item.kind, dict(item.settings)]
            for item in sorted(server.rules.values(), key=lambda item: item.id)
        ],
        "onboarding": server.onboarding and dict(server.onboarding),
    }


def load_server(data: Mapping[str, Any], now: Server) -> Server:
    """What :func:`dump_server` saved. The rest is taken from how the server is now."""
    roles = {
        int(id): Role(int(id), int(granted), name, position, managed, settings)
        for id, name, granted, position, managed, settings in data["roles"]
    }
    channels = {
        int(id): Channel(
            int(id),
            name,
            type,
            None if parent is None else int(parent),
            position,
            {
                int(who): Overwrite(int(allow), int(deny), is_member)
                for who, allow, deny, is_member in overwrites
            },
            settings,
        )
        for id, name, type, parent, position, overwrites, settings in data["channels"]
    }
    found = replace(now, roles=roles, channels=channels)
    if "server" not in data:
        return found  # it was saved before these ones existed
    name, settings = data["server"]
    rules = data["rules"]
    return replace(
        found,
        name=name,
        settings=settings,
        rules=rules
        if rules is None
        else {
            int(id): Rule(int(id), called, kind, values)
            for id, called, kind, values in rules
        },
        onboarding=data["onboarding"],
    )
