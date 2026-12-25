"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Compares what a proposal wants with how the server is, and works out how to do it. Nothing here
# knows about rcrd or the database. This is the only place that decides what has changed meanwhile.
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from .operations import (
    CHANNEL_SETTINGS,
    RULE_SETTINGS,
    CreateOperation,
    DeleteOperation,
    MoveOperation,
    Operation,
    SetOperation,
    creation_order,
    resolve,
    same,
    to_json,
)
from .permissions import CHANNEL, ELEVATED, PERMISSIONS, bit, has
from .state import (
    ANNOUNCEMENT,
    CATEGORY,
    CHANNEL_DEFAULTS,
    CHANNEL_TYPES,
    FORUM,
    KEYWORDS,
    MAX_CHANNELS,
    MAX_IN_CATEGORY,
    MAX_ROLES,
    MEDIA,
    MENTIONS,
    PRESETS,
    PROFILES,
    ROLE_DEFAULTS,
    RULE_DEFAULTS,
    RULE_TYPES,
    SPAM,
    STAGE,
    Channel,
    Lane,
    Overwrite,
    Place,
    Role,
    Rule,
    Server,
    Who,
    digest,
    from_key,
    needed_to_enter,
    to_key,
)

__all__ = (
    "Batch",
    "Check",
    "Difference",
    "Outcome",
    "adapt",
    "allowed",
    "batches",
    "check",
    "compare",
    "describe",
    "differences",
    "last_first",
    "locks_out",
    "new_channel",
    "place",
    "positions",
    "problem",
    "read",
    "review",
    "risk",
    "simulate",
    "too_much",
    "unavailable",
    "with_new",
    "with_overwrites",
)

_MANAGE = ("manage_guild", "manage_channels", "manage_roles")
_ROLES: Lane = "role", None
_OF_COMMUNITY = ("rules_channel", "updates_channel", "safety_channel", "locale")
_DEFAULT_CHANNELS, _OPEN_CHANNELS = 7, 5
"""What Discord asks for to turn the onboarding on."""


class Outcome(StrEnum):
    READY = "ready"
    DONE = "done"
    """The server is already like that."""
    CONFLICT = "conflict"
    """Someone changed the same thing."""
    GONE = "gone"
    LOCKED = "locked"
    """The bot cannot change it."""


@dataclass(frozen=True, slots=True)
class Check:
    outcome: Outcome
    current: Any = None

    @property
    def is_problem(self) -> bool:
        return self.outcome not in (Outcome.READY, Outcome.DONE)


class _Gone(Exception):
    """What has to be changed is not there."""


class _Hidden(_Gone):
    """The bot cannot read it."""


# -- reading the state


def _target(server: Server, operation: Operation) -> Channel | Role | Rule:
    found: Channel | Role | Rule | None
    if operation.type == "role":
        found = server.roles.get(operation.target)
    elif operation.type == "rule":
        if server.rules is None:
            raise _Hidden
        found = server.rules.get(operation.target)
    else:
        found = server.channels.get(operation.target)
        if found is not None and found.type not in CHANNEL_TYPES:
            found = None
    if found is None:
        raise _Gone
    return found


def _value(server: Server, operation: SetOperation) -> Any:
    path, permission = operation.path, operation.permission
    if operation.type in ("server", "onboarding"):
        if operation.target != server.id:
            raise _Gone
        if operation.type == "server":
            return server.name if path == "name" else server.settings.get(path)
        if server.onboarding is None:
            raise _Hidden
        return server.onboarding.get(path)
    target = _target(server, operation)
    if isinstance(target, Rule):
        if target.kind not in RULE_SETTINGS[path][0]:
            raise _Gone
        return target.name if path == "name" else target.settings.get(path)
    if isinstance(target, Role):
        if permission is not None:
            return has(target.permissions, permission)
        return target.name if path == "name" else target.settings.get(path)
    if permission is not None:
        subject = operation.subject or 0
        overwrite = target.overwrites.get(subject)
        if overwrite is None:
            # A role can get its first ones, but a member cannot be added from here.
            if subject not in server.roles:
                raise _Gone
            return "inherit"
        if overwrite.allow & bit(permission):
            return "allow"
        return "deny" if overwrite.deny & bit(permission) else "inherit"
    if target.type not in CHANNEL_SETTINGS[path][0]:
        raise _Gone
    if path == "kind":
        return target.type
    return target.name if path == "name" else target.settings.get(path)


def _order(server: Server) -> dict[Lane, list[int]]:
    return {**server.lanes(), _ROLES: server.ranking()}


def _place_in(lanes: Mapping[Lane, Sequence[int]], lane: Lane, target: int) -> Place:
    found = lanes[lane]
    index = found.index(target)
    return Place(lane[1], found[index - 1] if index else None)


def place(server: Server, kind: str, target: int) -> Place | None:
    """Where a role or a channel is, if it exists."""
    lane = _ROLES
    if kind == "channel":
        if target not in server.channels:
            return None
        lane = server.channels[target].lane
    order = _order(server)
    if target not in order.get(lane, ()):
        return None
    return _place_in(order, lane, target)


def _saved(server: Server, operation: Operation) -> dict[str, Any] | None:
    """Everything that is known about what is going to be deleted, to create it again."""
    try:
        target = _target(server, operation)
    except _Gone:
        return None

    def names(found: Overwrite) -> dict[str, str]:
        return {
            name: "allow" if found.allow & value else "deny"
            for name, value in PERMISSIONS.items()
            if name in CHANNEL and (found.allow | found.deny) & value
        }

    where = (
        None
        if operation.type == "rule"
        else place(server, operation.type, operation.target)
    ) or Place(None, None)
    found: dict[str, Any] = {
        "name": target.name,
        "kind": None,
        "place": where.to_dict(),
        "settings": dict(target.settings),
        "permissions": [],
        "overwrites": {},
        "children": [],
        "channels": {},
    }
    if isinstance(target, Role):
        found["permissions"] = [n for n in PERMISSIONS if has(target.permissions, n)]
        found["channels"] = {
            str(channel.id): permissions
            for channel in server.channels.values()
            if target.id in channel.overwrites
            and (permissions := names(channel.overwrites[target.id]))
        }
        return found
    if isinstance(target, Rule):
        found["kind"] = target.kind
        return found
    found["kind"] = target.type
    # The ones of a member cannot be given from here.
    found["overwrites"] = {
        str(id): permissions
        for id, item in target.overwrites.items()
        if id in server.roles and (permissions := names(item))
    }
    found["children"] = [
        [str(id) for id in row]
        for (_, parent), row in server.lanes().items()
        if parent == target.id
    ]
    return found


def read(server: Server, operation: Operation) -> Any:
    """The value that something has now, or ``None`` if it is gone."""
    if isinstance(operation, DeleteOperation):
        return _saved(server, operation)
    if isinstance(operation, CreateOperation):
        try:
            target = _target(server, operation)
        except _Gone:
            return None
        id, now = to_key(target.id), digest(target)
        return {**operation.after, "id": id, "digest": now}
    if isinstance(operation, MoveOperation):
        return place(server, operation.type, operation.target)
    try:
        return _value(server, operation)
    except _Gone:
        return None


# -- what does not exist yet


def new_channel(server: Server, operation: CreateOperation) -> Channel:
    """How a channel is right after creating it."""
    assert operation.kind is not None
    parent = server.channels.get(operation.parent or 0)
    return Channel(
        operation.target,
        operation.name,
        operation.kind,
        operation.parent,
        # After the rest, in the order in which they are created.
        1_000_000 - operation.target,
        parent.overwrites if operation.synced and parent is not None else {},
        {
            path: value
            for path, value in CHANNEL_DEFAULTS.items()
            if operation.kind in CHANNEL_SETTINGS[path][0]
        },
    )


def new_rule(operation: CreateOperation) -> Rule:
    """How a rule of AutoMod is before choosing what it does."""
    assert operation.kind is not None
    settings = {
        path: value
        for path, value in RULE_DEFAULTS.items()
        if operation.kind in RULE_SETTINGS[path][0]
    }
    return Rule(operation.target, operation.name, operation.kind, settings)


def _exists(server: Server, kind: str, id: int) -> bool:
    return id in (server.roles if kind == "role" else server.channels)


def with_new(server: Server, operations: Iterable[Operation]) -> Server:
    """The server with what a proposal creates, before giving it any other value."""
    new = [
        item
        for item in operations
        if isinstance(item, CreateOperation) and item.target < 0
    ]
    # A channel can use the permissions of a category that is created too.
    for item in sorted(new, key=lambda item: creation_order(item.type, item.kind)):
        if item.type == "role":
            role = Role(item.target, 0, item.name, settings=dict(ROLE_DEFAULTS))
            server = server.with_role(role)
        elif item.type == "rule":
            server = server.with_rule(new_rule(item))
        else:
            server = server.with_channel(new_channel(server, item))
    return server


# -- comparing


def compare(server: Server, operation: SetOperation) -> Check:
    """The table of conflicts: what to do with a change, given the current value."""
    try:
        current = _value(server, operation)
    except _Hidden:
        return Check(Outcome.LOCKED)
    except _Gone:
        return Check(Outcome.GONE)
    channel = server.channels.get(operation.target)
    kind = channel.type if operation.type == "channel" and channel else None
    if same(operation.path, current, operation.after, kind):
        return Check(Outcome.DONE, current)
    # What was already there without existing is not a problem of this change.
    added = operation.references(operation.after) - operation.references(current)
    if not all(_exists(server, *item) for item in added):
        return Check(Outcome.GONE, current)
    if operation.path == "icon" and current == "image":
        return Check(Outcome.LOCKED, current)  # it could not be undone
    if same(operation.path, current, operation.before, kind):
        return Check(Outcome.READY, current)
    return Check(Outcome.CONFLICT, current)


def _move(
    server: Server, lanes: dict[Lane, list[int]], operation: MoveOperation
) -> Check:
    """Move something in the lists, if it can be done.

    Only the category is compared, and not what goes before it: that changes when anything else is
    added or moved, and nobody would understand that conflict.
    """
    try:
        target = _target(server, operation)
    except _Gone:
        return Check(Outcome.GONE)
    lane = target.lane if isinstance(target, Channel) else _ROLES
    if operation.target not in lanes[lane]:
        return Check(Outcome.GONE)  # @everyone
    current = _place_in(lanes, lane, operation.target)
    wanted = operation.after
    if current.parent not in (operation.before.parent, wanted.parent):
        return Check(Outcome.CONFLICT, current)
    if wanted.parent is not None:
        category = server.channels.get(wanted.parent)
        if category is None or category.type != CATEGORY:
            return Check(Outcome.GONE, current)
        if lane[0] == "category":
            return Check(Outcome.CONFLICT, current)
    to: Lane = lane[0], wanted.parent
    if wanted.after is not None and wanted.after not in lanes.get(to, ()):
        return Check(Outcome.CONFLICT, current)  # what went before it is not there
    if current == wanted:
        return Check(Outcome.DONE, current)
    lanes[lane].remove(operation.target)
    row = lanes.setdefault(to, [])
    index = 0 if wanted.after is None else row.index(wanted.after) + 1
    row.insert(index, operation.target)
    return Check(Outcome.READY, current)


def _compare_creation(server: Server, operation: CreateOperation) -> Check:
    if operation.target > 0:
        return Check(Outcome.DONE)  # by an earlier attempt
    if operation.parent is not None:
        category = server.channels.get(operation.parent)
        if category is None or category.type != CATEGORY:
            return Check(Outcome.GONE)
    return Check(Outcome.READY)


def _compare_deletion(server: Server, operation: DeleteOperation) -> Check:
    try:
        target = _target(server, operation)
    except _Hidden:
        return Check(Outcome.LOCKED)
    except _Gone:
        return Check(Outcome.DONE)
    now = digest(target)
    same = now == operation.before
    return Check(Outcome.READY if same else Outcome.CONFLICT, now)


def _compare_all(
    server: Server, operations: Sequence[Operation]
) -> tuple[dict[str, Check], dict[Lane, list[int]]]:
    """Compare everything. The server has to have what is created already."""
    lanes = _order(server)
    found = {}
    for item in operations:
        match item:
            case MoveOperation():
                found[item.id] = _move(server, lanes, item)
            case SetOperation():
                found[item.id] = compare(server, item)
            case CreateOperation():
                found[item.id] = _compare_creation(server, item)
            case DeleteOperation():
                found[item.id] = _compare_deletion(server, item)
    return found, lanes


def check(server: Server, operations: Sequence[Operation]) -> dict[str, Check]:
    """Compare each change with the server, by the ID of the operation."""
    server = with_new(server, operations)
    found, _ = _compare_all(server, operations)
    changed = {
        item.target
        for item in operations
        if isinstance(item, SetOperation) and item.subject is not None
    }
    for operation in operations:
        result = found[operation.id]
        if (
            isinstance(operation, CreateOperation)
            and operation.synced
            and operation.target in changed
            and not _can_copy(server, operation)
        ):
            found[operation.id] = Check(Outcome.LOCKED)
        if result.outcome is Outcome.READY and not _can(server, server.me, operation):
            found[operation.id] = Check(Outcome.LOCKED, result.current)
    return found


# -- who can do it


def _can_copy(server: Server, operation: CreateOperation) -> bool:
    """Whether the bot can give a new channel the permissions of its category, with some changes.

    Without them Discord copies them by itself, but with them the bot has to have all of them.
    """
    base = server.base(server.me)
    if has(base, "administrator"):
        return True
    used = bit("manage_roles")
    for item in server.channels[operation.target].overwrites.values():
        if (item.allow | item.deny) & (~base | used):
            return False
    return True


def _can_manage(server: Server, who: Who, operation: Operation) -> bool:
    """The same for the settings of the server, AutoMod and the onboarding."""
    base = server.base(who)
    if not has(base, "manage_guild"):
        return False
    if operation.type == "rule":
        if isinstance(operation, SetOperation) and operation.path == "timeout":
            return not operation.after or has(base, "moderate_members")
        return True
    if operation.type == "onboarding" and isinstance(operation, SetOperation):
        if not has(base, "manage_roles"):
            return False
        # Whoever answers gets the roles, so they cannot be over whoever changes it.
        return all(
            (role := server.roles.get(id)) is not None
            and not role.managed
            and id != server.id
            and server.outranks(who, role)
            for kind, id in _new_roles(operation)
            if kind == "role"
        )
    return True


def _new_roles(operation: SetOperation) -> set[tuple[str, int]]:
    return operation.references(operation.after) - operation.references(
        operation.before
    )


def _can(server: Server, who: Who, operation: Operation) -> bool:
    """Whether someone could make a change by themselves in Discord."""
    if operation.type in ("server", "rule", "onboarding"):
        return _can_manage(server, who, operation)
    try:
        target = _target(server, operation)
    except _Gone:
        return False
    base = server.base(who)
    is_owner = who.id == server.owner_id
    is_admin = has(base, "administrator")

    if isinstance(target, Rule):
        return False
    if isinstance(operation, CreateOperation):
        if isinstance(target, Role):
            return has(base, "manage_roles")
        category = server.channels.get(operation.parent or 0)
        return has(base, "manage_channels") and (
            category is None or server.can_edit(who, category)
        )
    if isinstance(target, Role):
        if not has(base, "manage_roles") or target.managed:
            return False
        if not server.outranks(who, target):
            return False
        if isinstance(operation, MoveOperation):
            if target.id == server.id:
                return False
            above = server.roles.get(operation.after.after or 0)
            # Right under the highest one is as far as it goes.
            if above is None:
                return is_owner
            return server.outranks(who, above, or_equal=True)
        if isinstance(operation, DeleteOperation):
            return target.id != server.id
        if operation.permission is None:
            return target.id != server.id
        return has(base, operation.permission)

    if isinstance(operation, MoveOperation):
        if not has(base, "manage_channels") or not server.can_edit(who, target):
            return False
        category = server.channels.get(operation.after.parent or 0)
        return (
            not operation.changes_parent
            or category is None
            or server.can_edit(who, category)
        )
    if isinstance(operation, DeleteOperation):
        return target.id not in server.needed and server.can_edit(who, target)
    if operation.permission is None:
        return server.can_edit(who, target)

    # The permissions of a channel
    here = server.permissions(who, target)
    if not has(here, "manage_roles", *needed_to_enter(target)):
        return False
    if who.id == server.me.id and not server.can_edit(who, target):
        return False
    if operation.permission == "manage_roles":
        return is_admin  # Discord only lets administrators touch this one
    subject = server.roles.get(operation.subject or 0)
    if (
        subject is not None
        and subject.id != server.id
        and who.id != server.me.id
        # Anyone who hides a channel can let the bot in, or it could not take care of it.
        and not (
            subject.id in server.me.roles
            and operation.after == "allow"
            and operation.permission in ("view_channel", "connect")
        )
        and not server.outranks(who, subject)
    ):
        return False
    return has(base | here, operation.permission)


def allowed(server: Server, who: Who, operations: Sequence[Operation]) -> bool:
    """Whether someone could make all the changes by themselves in Discord."""
    server = with_new(server, operations)
    return all(
        _can(server, who, operation)
        for operation in operations
        # What only has to stay like it is does not change anything, and what is done is done.
        if not (
            (
                isinstance(operation, SetOperation)
                and operation.before == operation.after
            )
            or (isinstance(operation, CreateOperation) and operation.target > 0)
            or (
                isinstance(operation, DeleteOperation)
                and read(server, operation) is None
            )
        )
    )


# -- how it would be


def with_overwrites(channel: Channel, operations: Iterable[SetOperation]) -> Channel:
    """Change some permissions of a channel, and keep the rest as they are."""
    found = dict(channel.overwrites)
    for item in operations:
        if item.permission is None or item.subject is None:
            continue
        old = found.get(item.subject, Overwrite(0, 0))
        mask = bit(item.permission)
        new = replace(
            old,
            allow=old.allow & ~mask | (mask if item.after == "allow" else 0),
            deny=old.deny & ~mask | (mask if item.after == "deny" else 0),
        )
        # The empty one of a member is kept, or its changes could not be undone.
        if new.allow or new.deny or new.is_member:
            found[item.subject] = new
        else:
            found.pop(item.subject, None)
    return replace(channel, overwrites=found)


def _set(server: Server, operation: SetOperation) -> Server:
    path, value = operation.path, operation.after
    if operation.type == "server":
        if path == "name":
            return replace(server, name=value)
        return replace(server, settings={**server.settings, path: value})
    if operation.type == "onboarding":
        return replace(server, onboarding={**(server.onboarding or {}), path: value})
    target = _target(server, operation)
    if isinstance(target, Rule):
        if path == "name":
            return server.with_rule(replace(target, name=value))
        settings = {**target.settings, path: value}
        return server.with_rule(replace(target, settings=settings))
    if isinstance(target, Role):
        if operation.permission is not None:
            mask = bit(operation.permission)
            left = target.permissions & ~mask
            permissions = left | mask if operation.after else left
            return server.with_role(replace(target, permissions=permissions))
        if operation.path == "name":
            return server.with_role(replace(target, name=operation.after))
        settings = {**target.settings, operation.path: operation.after}
        return server.with_role(replace(target, settings=settings))
    if operation.permission is not None:
        return server.with_channel(with_overwrites(target, [operation]))
    if operation.path == "name":
        return server.with_channel(replace(target, name=operation.after))
    if operation.path == "kind":
        return server.with_channel(replace(target, type=operation.after))
    settings = {**target.settings, operation.path: operation.after}
    return server.with_channel(replace(target, settings=settings))


def simulate(server: Server, operations: Sequence[Operation]) -> Server:
    """How the server would be with the changes that can be made."""
    server = with_new(server, operations)
    checks, lanes = _compare_all(server, operations)
    found = server
    for operation in operations:
        if checks[operation.id].outcome is Outcome.READY:
            if isinstance(operation, SetOperation):
                found = _set(found, operation)
    if any(isinstance(item, MoveOperation) for item in operations):
        for index, id in enumerate(reversed(lanes.pop(_ROLES)), 1):
            found = found.with_role(replace(found.roles[id], position=index))
        for (_, parent), row in lanes.items():
            for index, id in enumerate(row):
                channel = found.channels[id]
                found = found.with_channel(
                    replace(channel, position=index, parent_id=parent)
                )
    for item in operations:
        if (
            isinstance(item, DeleteOperation)
            and checks[item.id].outcome is Outcome.READY
        ):
            if item.type == "role":
                found = found.without_role(item.target)
            elif item.type == "rule":
                found = found.without_rule(item.target)
            else:
                found = found.without_channel(item.target)
    return found


def locks_out(server: Server, who: Who, operations: Sequence[Operation]) -> bool:
    """Whether someone would lose control of the server, or of a channel that changes."""
    after = simulate(server, operations)
    had, left = server.base(who), after.base(who)
    if any(has(had, name) and not has(left, name) for name in _MANAGE):
        return True
    # A role can also change what someone does in every channel.
    everywhere = any(item.type == "role" for item in operations)
    targets = {item.target for item in operations if item.type == "channel"}
    if who.id == server.me.id:
        # The bot could not finish, or undo, a channel that it cannot see.
        server = with_new(server, operations)
    return any(
        server.can_edit(who, channel) and not after.can_edit(who, after.channels[id])
        for id, channel in server.channels.items()
        if (everywhere or id in targets) and id in after.channels
    )


def _too_many(server: Server, operations: Sequence[Operation]) -> bool:
    """Whether there would be too many channels or roles at some moment.

    What is deleted goes at the end, so it still counts.
    """
    made = [item for item in operations if isinstance(item, CreateOperation)]
    left = [item for item in operations if not isinstance(item, DeleteOperation)]
    new = Counter(i.kind for i in made if i.type == "rule" and i.target < 0)
    have = Counter(rule.kind for rule in (server.rules or {}).values())
    if any(have[kind] + n > RULE_TYPES[kind or 0] for kind, n in new.items()):
        return True
    if all(item.target > 0 for item in made) and not any(
        isinstance(item, MoveOperation) and item.changes_parent for item in operations
    ):
        return False

    def inside(found: Server) -> Counter[int | None]:
        return Counter(item.parent_id for item in found.channels.values())

    now = inside(server)
    for after in (with_new(server, made), simulate(server, left)):
        if (
            len(after.channels) > max(MAX_CHANNELS, len(server.channels))
            or len(after.roles) > max(MAX_ROLES, len(server.roles))
            or any(
                number > max(MAX_IN_CATEGORY, now[parent])
                for parent, number in inside(after).items()
                if parent is not None
            )
        ):
            return True
    return False


def _incomplete(server: Server, operations: Sequence[Operation]) -> str | None:
    """Why Discord would not accept how the server is left, if it is known."""
    types = {item.type for item in operations}
    if types.isdisjoint({"server", "rule", "onboarding"}):
        return None
    after = simulate(server, operations)
    touched = {item.target for item in operations if item.type == "rule"}
    for id, rule in (after.rules or {}).items():
        if id not in touched:
            continue
        found = rule.settings
        if rule.kind == SPAM:
            looks = True
        elif rule.kind == MENTIONS:
            looks = found["mention_limit"] > 0
        elif rule.kind == PRESETS:
            looks = bool(found["presets"])
        else:
            looks = bool(found["words"] or found["patterns"])
        if not looks or not (found["block"] or found["alert"] or found.get("timeout")):
            return "rule"
        if rule.kind in (KEYWORDS, PROFILES) and len(found["allowed"]) > 100:
            return "rule"
    if "server" in types and "COMMUNITY" in after.features:
        settings = after.settings
        paths = {item.path for item in operations if item.type == "server"}
        if (
            ("verification" in paths and settings["verification"] < 1)
            or ("media_filter" in paths and settings["media_filter"] < 2)
            or any(p in paths and settings[p] is None for p in _OF_COMMUNITY[:2])
        ):
            return "community"
    if "onboarding" in types and after.onboarding is not None:
        return _incomplete_onboarding(after, after.onboarding)
    return None


def _incomplete_onboarding(server: Server, found: Mapping[str, Any]) -> str | None:
    answers = [answer for item in found["questions"] for answer in item["answers"]]
    if any(not answer["roles"] and not answer["channels"] for answer in answers):
        return "answers"
    if not found["enabled"]:
        return None
    channels = {*found["channels"]}
    if found["advanced"]:
        channels |= {id for answer in answers for id in answer["channels"]}
    if len(channels) < _DEFAULT_CHANNELS:
        return "onboarding"
    everyone = Who(0)
    open = sum(
        has(server.permissions(everyone, channel), "view_channel", "send_messages")
        for id in channels
        if (channel := server.channels.get(from_key(id))) is not None
    )
    return "onboarding" if open < _OPEN_CHANNELS else None


def review(
    server: Server, operations: Sequence[Operation]
) -> tuple[dict[str, Check], str | None]:
    """Compare a proposal with the server, with the reason why it cannot be applied if any."""
    checks = check(server, operations)
    found = problem(checks)
    if found is None:
        ready = with_new(server, operations)
        if any(too_much(ready, item) for item in operations):
            found = "bitrate"
        elif any(unavailable(ready, item) for item in operations):
            found = "unavailable"
        elif _too_many(server, operations):
            found = "limit"
        elif locks_out(server, server.me, operations):
            found = "locks_bot"
        else:
            found = _incomplete(server, operations)
    return checks, found


# -- what to show


def _protects_less(operation: SetOperation) -> bool:
    if operation.path in ("verification", "media_filter"):
        return operation.after < operation.before
    return operation.path in ("enabled", "block") and not operation.after


def risk(server: Server, operation: Operation) -> str | None:
    """Why a change deserves a second look, if it does."""
    if isinstance(operation, DeleteOperation):
        return "deletes"
    if not isinstance(operation, SetOperation):
        return None
    if operation.before == operation.after:
        return None  # it only has to stay like that
    if operation.type == "onboarding":
        gives = [server.roles.get(id) for _, id in _new_roles(operation)]
        elevated = any(
            has(role.permissions, name) for role in gives if role for name in ELEVATED
        )
        return "sensitive" if elevated else None
    if operation.type in ("server", "rule"):
        return "safety" if _protects_less(operation) else None
    if operation.permission is None:
        return None
    if operation.permission == "administrator" and operation.after:
        return "administrator"
    if operation.after in (True, "allow") and operation.permission in ELEVATED:
        return "sensitive"
    if (
        operation.permission == "view_channel"
        and operation.subject == server.id
        and operation.before == "deny"
        and operation.after != "deny"
    ):
        return "public"
    return None


def problem(checks: Mapping[str, Check]) -> str | None:
    """Why the changes cannot be applied, as one of the codes of the errors."""
    if not checks:
        return "empty"
    outcomes = {item.outcome for item in checks.values()}
    for outcome in (Outcome.CONFLICT, Outcome.GONE, Outcome.LOCKED):
        if outcome in outcomes:
            return outcome.value
    return None if Outcome.READY in outcomes else "nothing_left"


def describe(
    server: Server, operations: Sequence[Operation], checks: Mapping[str, Check]
) -> dict[str, Any]:
    """What the dashboard shows of each change."""
    found: dict[str, Any] = {}
    for item in operations:
        found[item.id] = {
            "state": checks[item.id].outcome.value,
            "current": to_json(checks[item.id].current),
            "risk": risk(server, item),
        }
        if isinstance(item, DeleteOperation):
            found[item.id]["lost"] = _lost(server, item)
    return found


def _lost(server: Server, operation: DeleteOperation) -> dict[str, int]:
    """What goes away with something, apart from what Pikit can create again."""
    if operation.type == "role":
        channels = server.channels.values()
        used = sum(operation.target in item.overwrites for item in channels)
        return {"channels": used}
    target = server.channels.get(operation.target)
    if target is None or operation.type == "rule":
        return {}
    return {
        "children": sum(
            item.parent_id == target.id for item in server.channels.values()
        ),
        "people": sum(item.is_member for item in target.overwrites.values()),
    }


# -- how to do it


@dataclass(frozen=True, slots=True)
class Batch:
    """The changes that are made with a single request."""

    kind: str
    """The type of what changes, and ``roles`` or ``channels`` for their order."""
    action: str
    """``create``, ``edit``, ``sort`` or ``delete``."""
    target: int | None
    operations: tuple[Operation, ...]


def batches(operations: Iterable[Operation]) -> list[Batch]:
    """Join the changes of the same target, in the order in which they have to be made.

    Moving a channel to another category is done with its other changes, and its order after that.
    """
    operations = [*operations]
    edits: dict[tuple[str, int], list[Operation]] = {}
    moves: dict[str, list[Operation]] = {"role": [], "channel": []}
    made = [item for item in operations if isinstance(item, CreateOperation)]
    made.sort(key=lambda item: creation_order(item.type, item.kind))
    new: dict[int, list[Operation]] = {item.target: [item] for item in made}
    deleted = [item for item in operations if isinstance(item, DeleteOperation)]
    for item in operations:
        if isinstance(item, CreateOperation | DeleteOperation):
            continue
        if isinstance(item, SetOperation) and item.target in new:
            new[item.target].append(item)
            continue
        if isinstance(item, MoveOperation):
            moves[item.type].append(item)
            if not item.changes_parent:
                continue
        edits.setdefault((item.type, item.target), []).append(item)
    found = [Batch(i.type, "create", i.target, tuple(new[i.target])) for i in made]
    # The last ones can use what is created or changed before them.
    for kind in ("role", "channel", "rule", "server", "onboarding"):
        found += [
            Batch(kind, "edit", target, tuple(items))
            for (type, target), items in edits.items()
            if type == kind
        ]
        if moves.get(kind):
            found.append(Batch(f"{kind}s", "sort", None, tuple(moves[kind])))
    return found + [Batch(i.type, "delete", i.target, (i,)) for i in deleted]


def last_first(server: Server, found: Sequence[Batch]) -> list[Batch]:
    """Put what is deleted in the order that is easier to undo.

    The channels go before their categories, and from the last one, so the place that is saved for
    each one is after something that has not been deleted yet.
    """
    order = [id for row in _order(server).values() for id in row]
    where = {id: index for index, id in enumerate(order)}

    def key(batch: Batch) -> tuple[bool, bool, int]:
        channel = server.channels.get(batch.target or 0)
        is_category = channel is not None and channel.type == CATEGORY
        return batch.kind == "role", is_category, -where.get(batch.target or 0, 0)

    return [item for item in found if item.action != "delete"] + sorted(
        (item for item in found if item.action == "delete"), key=key
    )


def positions(
    server: Server, kind: str, operations: Sequence[Operation]
) -> list[tuple[int, int]]:
    """The numbers that Discord needs to leave the roles or the channels in order.

    Only the ones that change, and using the numbers that they already had when it is possible.
    """
    old = _order(server)
    _, new = _compare_all(server, operations)
    found: list[tuple[int, int]] = []
    if kind == "role":
        # From the lowest one, as the numbers of the roles grow upwards.
        before, after = old[_ROLES][::-1], new[_ROLES][::-1]
        different = [i for i, id in enumerate(after) if before[i] != id]
        if not different:
            return []
        numbers = {id: role.position for id, role in server.roles.items()}
        return _renumber(after, numbers, different[0], different[-1] + 1)
    else:
        rows = [row for lane, row in new.items() if lane != _ROLES]
        rows = [row for row in rows if row not in old.values()]
        numbers = {id: channel.position for id, channel in server.channels.items()}
    for row in rows:
        used = sorted(numbers[id] for id in row)
        if len(set(used)) != len(used):
            used = [*range(used[0], used[0] + len(used))]
        found += [
            (id, number)
            for id, number in zip(row, used, strict=True)
            if numbers[id] != number
        ]
    return found


def _renumber(
    order: Sequence[int], numbers: Mapping[int, int], start: int, end: int
) -> list[tuple[int, int]]:
    """Numbers for a part of the roles, without changing where the rest are.

    Discord allows roles with the same number, so there may not be enough between the ones around
    them. Then more roles change, first the lower ones, as the bot can always move those.
    """
    while True:
        low = numbers[order[start - 1]] if start else 0
        high = numbers[order[end]] if end < len(order) else None
        if high is None or high - low > end - start:
            break
        if start:
            start -= 1
        else:
            end += 1
    row = order[start:end]
    used = sorted(numbers[id] for id in row)
    if (
        len(set(used)) != len(used)
        or used[0] <= low
        or (high is not None and used[-1] >= high)
    ):
        used = [*range(low + 1, low + 1 + len(row))]
    return [
        (id, number)
        for id, number in zip(row, used, strict=True)
        if numbers[id] != number
    ]


def unavailable(server: Server, operation: Operation) -> bool:
    """Whether a change needs something that Discord has not unlocked in this server."""
    if isinstance(operation, CreateOperation):
        # The types of the rules have the same numbers as the ones of some channels.
        if operation.target > 0 or operation.type != "channel":
            return False
        if operation.kind == ANNOUNCEMENT:
            return "NEWS" not in server.features
        is_special = operation.kind in (STAGE, FORUM, MEDIA)
        return is_special and "COMMUNITY" not in server.features
    if not isinstance(operation, SetOperation) or operation.before == operation.after:
        return False
    if operation.type in ("server", "onboarding"):
        is_special = operation.type == "onboarding" or operation.path in _OF_COMMUNITY
        return is_special and "COMMUNITY" not in server.features
    if operation.type == "rule":
        return False
    needed = {
        "kind": "NEWS" if operation.after == ANNOUNCEMENT else None,
        "icon": "ROLE_ICONS" if operation.after else None,
        "colors": "ENHANCED_ROLE_COLORS" if "," in str(operation.after) else None,
    }.get(operation.path)
    return needed is not None and needed not in server.features


def too_much(server: Server, operation: Operation) -> bool:
    """Whether a value is over the limit of this server, which depends on its boosts."""
    if not isinstance(operation, SetOperation) or operation.path != "bitrate":
        return False
    channel = server.channels.get(operation.target)
    limit = 64000 if channel and channel.type == STAGE else server.max_bitrate
    return operation.after > limit


# -- using the changes again


def adapt(
    server: Server, operations: Sequence[Operation], names: Mapping[str, Sequence[Any]]
) -> list[Operation]:
    """Some changes that were written for another moment, or for another server.

    What does not exist is looked for by the name and the type that it had, and has to be the only one
    with them. The values before each change become the ones that there are now.
    """
    ids: dict[int, int] = {}
    here: dict[tuple[str, Any], list[int]] = {}
    for role in server.roles.values():
        here.setdefault((role.name.casefold(), "role"), []).append(role.id)
    for channel in server.channels.values():
        here.setdefault((channel.name.casefold(), channel.type), []).append(channel.id)
    for rule in (server.rules or {}).values():
        here.setdefault((rule.name.casefold(), "rule"), []).append(rule.id)
    known = {*server.roles, *server.channels, *(server.rules or {})}
    used = {id for item in operations for id in item.mentions()}
    for id in sorted(used - known):
        name, kind = names.get(str(id), (None, None))
        found = here.get((name.casefold(), kind), []) if isinstance(name, str) else []
        # Two things cannot become the same one.
        if id > 0 and len(found) == 1 and found[0] not in {*used, *ids.values()}:
            ids[id] = found[0]
    changed = [
        replace(item, target=server.id)
        if item.type in ("server", "onboarding")
        else resolve(item, ids)
        for item in operations
    ]
    ready = with_new(server, changed)
    return [_from_now(ready, item) for item in changed]


def _from_now(server: Server, operation: Operation) -> Operation:
    now = read(server, operation)
    if now is None and not isinstance(operation, SetOperation):
        return operation
    if isinstance(operation, DeleteOperation):
        return replace(operation, before=digest(_target(server, operation)))
    if isinstance(operation, MoveOperation) and now != operation.after:
        return replace(operation, before=now)
    if not isinstance(operation, SetOperation) or operation.before == operation.after:
        return operation  # what has to stay like it was is asked for on purpose
    check = compare(server, operation)
    if check.outcome is Outcome.CONFLICT:
        return replace(operation, before=check.current)
    return operation


# -- what has changed outside of Pikit


@dataclass(frozen=True, slots=True)
class Difference:
    """Something that is not like it was, as it is saved in the history."""

    type: str
    target: int
    path: str
    before: Any
    after: Any


def differences(old: Server, new: Server) -> list[Difference]:
    """What has changed between two moments."""
    found: list[Difference] = []
    groups: list[tuple[str, Mapping[int, Any], Mapping[int, Any]]] = [
        ("role", old.roles, new.roles),
        ("channel", old.channels, new.channels),
    ]
    if old.rules is not None and new.rules is not None:
        groups.append(("rule", old.rules, new.rules))
    # The settings that used something stop doing it when it is deleted, and nobody changed them.
    still = old
    for id in old.roles.keys() - new.roles.keys():
        still = still.without_mentions("role", id)
    for id in old.channels.keys() - new.channels.keys():
        still = still.without_mentions("channel", id)
    for kind, before, after in groups:
        if kind == "rule":
            before = still.rules or {}
        for id in after.keys() - before.keys():
            item = after[id]
            if isinstance(item, Role):
                made = CreateOperation("op1", kind, id, item.name)
            elif isinstance(item, Rule):
                made = CreateOperation("op1", kind, id, item.name, item.kind)
            elif item.type in CHANNEL_TYPES:
                made = CreateOperation(
                    "op1", kind, id, item.name, item.type, item.parent_id
                )
            else:
                continue
            found.append(Difference(kind, id, "create", None, read(new, made)))
        for id in before.keys() - after.keys():
            lost = _saved(old, DeleteOperation("op1", kind, id, ""))
            if lost is not None:
                found.append(Difference(kind, id, "delete", lost, None))
        for id in before.keys() & after.keys():
            found += _changes(kind, before[id], after[id], new)
    values = [("server", "name", old.name, new.name)] if old.name else []
    values += [
        (kind, path, was[path], now[path])
        for kind, was, now in (
            ("server", still.settings, new.settings),
            ("onboarding", still.onboarding or {}, new.onboarding or {}),
        )
        for path in now
        if path in was
    ]
    found += [
        Difference(kind, new.id, path, before, after)
        for kind, path, before, after in values
        if before != after
    ]
    order = {"create": 0, "delete": 2}
    found.sort(key=lambda item: (order.get(item.path, 1), item.type, item.target))
    return found + _moved(old, new)


def _changes(
    kind: str,
    old: Channel | Role | Rule,
    new: Channel | Role | Rule,
    server: Server,
) -> list[Difference]:
    values: list[tuple[str, Any, Any]] = [("name", old.name, new.name)]
    values += [
        (path, old.settings[path], new.settings[path])
        for path in new.settings
        if path in old.settings
    ]
    if isinstance(old, Role) and isinstance(new, Role):
        if old.permissions != new.permissions:
            values += [
                (
                    f"permissions.{name}",
                    has(old.permissions, name),
                    has(new.permissions, name),
                )
                for name in PERMISSIONS
            ]
    elif isinstance(old, Channel) and isinstance(new, Channel):
        if new.type not in CHANNEL_TYPES:
            return []
        values.append(("kind", old.type, new.type))
        nothing = Overwrite(0, 0)
        for id in sorted(old.overwrites.keys() | new.overwrites.keys()):
            before = old.overwrites.get(id, nothing)
            after = new.overwrites.get(id, nothing)
            is_member = before.is_member or after.is_member
            # What a role had is saved with the role, when it is deleted.
            if before == after or (id not in server.roles and not is_member):
                continue
            values += [
                (f"overwrites.{id}.{name}", _state(before, name), _state(after, name))
                for name in CHANNEL
            ]
    return [
        Difference(kind, new.id, path, before, after)
        for path, before, after in values
        if before != after
    ]


def _state(overwrite: Overwrite, permission: str) -> str:
    if overwrite.allow & bit(permission):
        return "allow"
    return "deny" if overwrite.deny & bit(permission) else "inherit"


def _moved(old: Server, new: Server) -> list[Difference]:
    """What is in another place, with as few things as possible.

    Moving one thing changes what goes next to many others, and those have not been moved.
    """
    before, after = _order(old), _order(new)
    lane_of = {id: lane for lane, row in before.items() for id in row}
    found = []
    for lane, row in after.items():
        kind = "role" if lane == _ROLES else "channel"
        # In the order of before, only with what was already in this list.
        index = {id: number for number, id in enumerate(before.get(lane, ()))}
        still = _longest([id for id in row if id in index], index)
        for id in row:
            if id not in lane_of or id in still:
                continue
            was = _place_in(before, lane_of[id], id)
            if was.parent is not None and was.parent not in new.channels:
                if lane[1] is None:
                    continue  # its category was deleted, and it stayed without it
            now = _place_in(after, lane, id)
            found.append(Difference(kind, id, "place", was.to_dict(), now.to_dict()))
    return found


def _longest(row: Sequence[int], index: Mapping[int, int]) -> set[int]:
    """The most things that are still in the same order as before."""
    tails: list[int] = []
    previous: dict[int, int | None] = {}
    for id in row:
        at = bisect_left([index[item] for item in tails], index[id])
        previous[id] = tails[at - 1] if at else None
        tails[at : at + 1] = [id]
    found: set[int] = set()
    last = tails[-1] if tails else None
    while last is not None:
        found.add(last)
        last = previous[last]
    return found
