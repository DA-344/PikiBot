"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What a proposal changes. Nothing here knows about rcrd or the database.
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .errors import PikitError
from .permissions import CHANNEL, PERMISSIONS
from .state import (
    ANNOUNCEMENT,
    CATEGORY,
    CHANNEL_DEFAULTS,
    CHANNEL_TYPES,
    FORUM,
    KEYWORDS,
    MEDIA,
    MENTIONS,
    PRESETS,
    PROFILES,
    ROLE_DEFAULTS,
    RULE_DEFAULTS,
    RULE_TYPES,
    STAGE,
    TEXT,
    VOICE,
    Place,
    from_key,
    swap,
    to_key,
)

__all__ = (
    "CHANNEL_SETTINGS",
    "MAX_BYTES",
    "MAX_OPERATIONS",
    "ONBOARDING_SETTINGS",
    "PLACE",
    "ROLE_SETTINGS",
    "RULE_SETTINGS",
    "SCHEMA",
    "SERVER_SETTINGS",
    "CreateOperation",
    "DeleteOperation",
    "MoveOperation",
    "Operation",
    "SetOperation",
    "creation_order",
    "dump",
    "is_emoji",
    "is_rewritten",
    "opposite",
    "parse",
    "parse_one",
    "resolve",
    "same",
    "to_json",
)

SCHEMA = 1
"""Version of the format in which the operations are saved."""
MAX_OPERATIONS = 100
MAX_BYTES = 64 * 1024
MAX_NAME = 100

PLACE = "place"
"""The path of moving something, where the rest have the property that they change."""

_ID = re.compile(r"op[1-9][0-9]{0,8}")
_TARGET = re.compile(r"[1-9][0-9]{0,19}")
_NEW = re.compile(r"new:[1-9][0-9]{0,3}")
_DIGEST = re.compile(r"[0-9a-f]{32}")
_REGION = re.compile(r"[a-z0-9-]{1,32}")
_COLORS = re.compile(r"(#[0-9a-f]{6}(,#[0-9a-f]{6}){0,2})?")
_LOWERCASE = frozenset({TEXT, ANNOUNCEMENT, FORUM, MEDIA})
_TALK = frozenset({VOICE, STAGE})
_POSTS = frozenset({FORUM, MEDIA})


@dataclass(frozen=True, slots=True)
class SetOperation:
    """Give a value to a property of something that exists."""

    id: str
    type: str
    target: int
    path: str
    before: Any
    """The value that whoever proposed it saw."""
    after: Any

    def to_dict(self) -> dict[str, Any]:
        # JavaScript loses precision with the IDs, so they are strings.
        return {
            "id": self.id,
            "action": "set",
            "type": self.type,
            "target": to_key(self.target),
            "path": self.path,
            "from": self.before,
            "to": self.after,
        }

    @property
    def permission(self) -> str | None:
        """The name of the permission that it changes, if it is about one."""
        if self.path.startswith(("permissions.", "overwrites.")):
            return self.path.rpartition(".")[2]
        return None

    @property
    def subject(self) -> int | None:
        """The role or member whose permissions change in a channel."""
        if self.path.startswith("overwrites."):
            return from_key(self.path.split(".")[1])
        return None

    def references(self, value: Any) -> set[tuple[str, int]]:
        """The channels and the roles that one of its values has inside."""
        found: set[tuple[str, int]] = set()

        def add(kind: str, id: int) -> int:
            found.add((kind, id))
            return id

        swap(self.type, self.path, value, add)
        return found

    def mentions(self) -> set[int]:
        """The IDs of everything that it is about."""
        used = self.references(self.before) | self.references(self.after)
        found = {id for id in (self.target, self.subject) if id is not None}
        if self.type in ("server", "onboarding"):
            found = set()  # their ID is the one of @everyone
        return found | {id for _, id in used}


@dataclass(frozen=True, slots=True)
class MoveOperation:
    """Change the order, or the category of a channel."""

    id: str
    type: str
    target: int
    before: Place
    after: Place

    path = PLACE

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": "move",
            "type": self.type,
            "target": to_key(self.target),
            "from": self.before.to_dict(),
            "to": self.after.to_dict(),
        }

    @property
    def changes_parent(self) -> bool:
        return self.before.parent != self.after.parent

    def mentions(self) -> set[int]:
        """The IDs of everything that it is about."""
        return {
            id
            for id in (
                self.target,
                self.before.parent,
                self.before.after,
                self.after.parent,
                self.after.after,
            )
            if id is not None
        }


@dataclass(frozen=True, slots=True)
class CreateOperation:
    """Create a role, a rule of AutoMod, or a channel at the end of a category.

    The rest of its settings are other operations, which are done with the same request.
    """

    id: str
    type: str
    target: int
    """A temporary ID, which is negative."""
    name: str
    kind: int | None = None
    """The type of the channel, or what the rule looks for."""
    parent: int | None = None
    synced: bool = False
    """Whether it starts with the permissions of its category."""

    path = "create"
    before = None

    @property
    def after(self) -> dict[str, Any]:
        if self.type == "role":
            return {"name": self.name}
        if self.type == "rule":
            return {"name": self.name, "kind": self.kind}
        return {
            "name": self.name,
            "kind": self.kind,
            "parent": to_key(self.parent),
            "synced": self.synced,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": "create",
            "type": self.type,
            "target": to_key(self.target),
            "values": self.after,
        }

    def mentions(self) -> set[int]:
        """The IDs of everything that it is about."""
        return {id for id in (self.target, self.parent) if id is not None}


@dataclass(frozen=True, slots=True)
class DeleteOperation:
    """Delete a channel, a role or a rule. What it had cannot always be recovered completely."""

    id: str
    type: str
    target: int
    before: str
    """The digest of how it was, to notice if it changed since someone chose to delete it."""

    path = "delete"
    after = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": "delete",
            "type": self.type,
            "target": to_key(self.target),
            "from": self.before,
        }

    def mentions(self) -> set[int]:
        """The IDs of everything that it is about."""
        return {self.target}


type Operation = SetOperation | MoveOperation | CreateOperation | DeleteOperation


# -- values


def _name(value: Any) -> Any:
    if not isinstance(value, str) or not value.isprintable():
        raise PikitError("invalid")
    if not 1 <= len(value.strip()) <= MAX_NAME:
        raise PikitError("invalid")
    return value.strip()


def _long(value: Any) -> Any:
    # Forums allow 4096 characters, and the rest 1024. Discord rejects it if there are too many.
    if not isinstance(value, str) or len(value) > 4096 or "\0" in value:
        raise PikitError("invalid")
    return value.strip()


def _flag(value: Any) -> Any:
    if not isinstance(value, bool):
        raise PikitError("invalid")
    return value


def _between(low: int, high: int) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if type(value) is not int or not low <= value <= high:
            raise PikitError("invalid")
        return value

    return check


def _one_of(*options: Any) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        # In Python True is 1, but not in what is saved.
        if isinstance(value, bool) or value not in options:
            raise PikitError("invalid")
        return value

    return check


def _colors(value: Any) -> Any:
    if not isinstance(value, str) or not _COLORS.fullmatch(value):
        raise PikitError("invalid")
    return value


def is_emoji(value: Any) -> bool:
    """Whether it can be an emoji: the ID of a custom one, or the character of a normal one."""
    if not isinstance(value, str):
        return False
    if re.fullmatch(r"[1-9][0-9]{14,19}", value):
        return True
    return (
        1 <= len(value) <= 32
        and any(ord(letter) > 0x7F for letter in value)
        and not any(letter.isalpha() or letter.isspace() for letter in value)
    )


def _emoji(value: Any) -> Any:
    if value != "" and not is_emoji(value):
        raise PikitError("invalid")
    return value


def _icon(value: Any) -> Any:
    # An image can only be seen: once it is replaced, nobody has it to undo it.
    if value not in ("", "image") and (not is_emoji(value) or value.isdecimal()):
        raise PikitError("invalid")
    return value


def _region(value: Any) -> Any:
    if value is not None and (
        not isinstance(value, str) or not _REGION.fullmatch(value)
    ):
        raise PikitError("invalid")
    return value


def _tags(value: Any) -> Any:
    if not isinstance(value, list) or len(value) > 20:
        raise PikitError("invalid")
    for tag in value:
        if not isinstance(tag, dict) or set(tag) != {"id", "name", "emoji", "locked"}:
            raise PikitError("invalid")
        if tag["id"] is not None:
            _snowflake(tag["id"])
        if len(_name(tag["name"])) > 20 or tag["name"] != tag["name"].strip():
            raise PikitError("invalid")
        _emoji(tag["emoji"])
        _flag(tag["locked"])
    return value


def _text(low: int, high: int) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if not isinstance(value, str) or not low <= len(value.strip()) <= high:
            raise PikitError("invalid")
        if "\0" in value:
            raise PikitError("invalid")
        return value.strip()

    return check


def _list(
    most: int, check: Callable[[Any], Any], *, least: int = 0
) -> Callable[[Any], Any]:
    """A list without repeated things."""

    def read(value: Any) -> Any:
        if not isinstance(value, list) or not least <= len(value) <= most:
            raise PikitError("invalid")
        found = [check(item) for item in value]
        if len({json.dumps(item) for item in found}) != len(found):
            raise PikitError("invalid")
        return found

    return read


def _key(value: Any) -> Any:
    """Something else, which can be created in the same proposal."""
    _reference(value)
    return value


def _or_none(check: Callable[[Any], Any]) -> Callable[[Any], Any]:
    return lambda value: None if value is None else check(value)


def _fields(checks: dict[str, Callable[[Any], Any]]) -> Callable[[Any], Any]:
    def read(value: Any) -> Any:
        if not isinstance(value, dict) or set(value) != set(checks):
            raise PikitError("invalid")
        return {name: check(value[name]) for name, check in checks.items()}

    return read


def _known(value: Any) -> Any:
    """The ID of a question or an answer, which is only known by Discord."""
    if value is not None:
        _snowflake(value)
    return value


_ANSWER = _fields(
    {
        "id": _known,
        "title": _text(1, 50),
        "description": _text(0, 100),
        "emoji": _emoji,
        "roles": _list(50, _key),
        "channels": _list(50, _key),
    }
)
_QUESTION = _fields(
    {
        "id": _known,
        "title": _text(1, 100),
        "kind": _one_of(0, 1),
        "single": _flag,
        "required": _flag,
        "shown": _flag,
        "answers": _list(50, _ANSWER, least=1),
    }
)
_WITH_WORDS = frozenset({KEYWORDS, PROFILES})
_ALL_RULES = frozenset(RULE_TYPES)

CHANNEL_SETTINGS: dict[str, tuple[frozenset[int], Callable[[Any], Any]]] = {
    "name": (CHANNEL_TYPES, _name),
    "kind": (frozenset({TEXT, ANNOUNCEMENT}), _one_of(TEXT, ANNOUNCEMENT)),
    "topic": (_LOWERCASE, _long),
    "nsfw": (_LOWERCASE | _TALK, _flag),
    "slowmode": (_LOWERCASE - {ANNOUNCEMENT} | _TALK, _between(0, 21600)),
    "thread_slowmode": (_LOWERCASE - {ANNOUNCEMENT}, _between(0, 21600)),
    "archive_after": (_LOWERCASE, _one_of(60, 1440, 4320, 10080)),
    "bitrate": (_TALK, _between(8000, 384000)),
    "user_limit": (_TALK, _between(0, 10000)),
    "video_quality": (_TALK, _one_of(1, 2)),
    "region": (_TALK, _region),
    "tags": (_POSTS, _tags),
    "reaction": (_POSTS, _emoji),
    "require_tag": (_POSTS, _flag),
    "sort_order": (_POSTS, _one_of(None, 0, 1)),
    "layout": (frozenset({FORUM}), _one_of(0, 1, 2)),
}
"""What can be changed in each type of channel, and how to check its values."""
ROLE_SETTINGS: dict[str, Callable[[Any], Any]] = {
    "name": _name,
    "colors": _colors,
    "icon": _icon,
    "hoist": _flag,
    "mentionable": _flag,
}
SERVER_SETTINGS: dict[str, Callable[[Any], Any]] = {
    "name": _text(2, 100),
    "description": _text(0, 300),
    "verification": _between(0, 4),
    "notifications": _one_of(0, 1),
    "media_filter": _between(0, 2),
    "afk_channel": _or_none(_key),
    "afk_timeout": _one_of(60, 300, 900, 1800, 3600),
    "system_channel": _or_none(_key),
    "welcome": _flag,
    "welcome_replies": _flag,
    "boosts": _flag,
    "tips": _flag,
    "progress_bar": _flag,
    "rules_channel": _or_none(_key),
    "updates_channel": _or_none(_key),
    "safety_channel": _or_none(_key),
    "locale": _text(2, 10),
}
RULE_SETTINGS: dict[str, tuple[frozenset[int], Callable[[Any], Any]]] = {
    "name": (_ALL_RULES, _name),
    "enabled": (_ALL_RULES, _flag),
    "words": (_WITH_WORDS, _list(1000, _text(1, 60))),
    "patterns": (_WITH_WORDS, _list(10, _text(1, 260))),
    "presets": (frozenset({PRESETS}), _list(3, _one_of(1, 2, 3))),
    "allowed": (_WITH_WORDS | {PRESETS}, _list(1000, _text(1, 60))),
    "mention_limit": (frozenset({MENTIONS}), _between(0, 50)),
    "raids": (frozenset({MENTIONS}), _flag),
    "block": (_ALL_RULES, _flag),
    "message": (_ALL_RULES - {PROFILES}, _text(0, 150)),
    "alert": (_ALL_RULES, _or_none(_key)),
    "timeout": (frozenset({KEYWORDS, MENTIONS}), _between(0, 2419200)),
    "exempt_roles": (_ALL_RULES, _list(20, _key)),
    "exempt_channels": (_ALL_RULES, _list(50, _key)),
}
"""What can be changed in each type of rule, and how to check its values."""
ONBOARDING_SETTINGS: dict[str, Callable[[Any], Any]] = {
    "enabled": _flag,
    "advanced": _flag,
    "channels": _list(500, _key),
    "questions": _list(15, _QUESTION),
}
_SETTINGS = {
    "server": SERVER_SETTINGS,
    "onboarding": ONBOARDING_SETTINGS,
    "rule": {path: check for path, (_, check) in RULE_SETTINGS.items()},
}


# -- reading them


def _reference(value: Any) -> int:
    """The ID of something that exists, or that is created in the same proposal."""
    if isinstance(value, str) and _NEW.fullmatch(value):
        return from_key(value)
    return _snowflake(value)


def _snowflake(value: Any) -> int:
    if not isinstance(value, str) or not _TARGET.fullmatch(value):
        raise PikitError("invalid")
    if (found := int(value)) >= 2**63:
        raise PikitError("invalid")
    return found


def _place(value: Any, *, is_role: bool) -> Place:
    if not isinstance(value, dict) or set(value) != {"parent", "after"}:
        raise PikitError("invalid")
    parent, after = (
        None if value[key] is None else _reference(value[key])
        for key in ("parent", "after")
    )
    if is_role and parent is not None:
        raise PikitError("invalid")
    return Place(parent, after)


def _validator(kind: str, path: Any) -> Callable[[Any], Any]:
    if not isinstance(path, str):
        raise PikitError("invalid")
    if kind in _SETTINGS:
        if path not in _SETTINGS[kind]:
            raise PikitError("invalid")
        return _SETTINGS[kind][path]
    if kind == "role":
        if path in ROLE_SETTINGS:
            return ROLE_SETTINGS[path]
        prefix, _, permission = path.partition(".")
        if prefix == "permissions" and permission in PERMISSIONS:
            return _flag
    elif path in CHANNEL_SETTINGS:
        return CHANNEL_SETTINGS[path][1]
    elif path.startswith("overwrites.") and path.count(".") == 2:
        _, subject, permission = path.split(".")
        _reference(subject)
        if permission in CHANNEL:
            return _one_of("allow", "deny", "inherit")
    raise PikitError("invalid")


def _create(id: str, kind: str, data: dict[str, Any]) -> CreateOperation:
    values = data["values"]
    expected = {
        "role": {"name"},
        "rule": {"name", "kind"},
        "channel": {"name", "kind", "parent", "synced"},
    }[kind]
    if not isinstance(values, dict) or set(values) != expected:
        raise PikitError("invalid")
    target, name = _reference(data["target"]), _name(values["name"])
    if target > 0:
        raise PikitError("invalid")
    if kind == "role":
        return CreateOperation(id, kind, target, name)
    if kind == "rule":
        return CreateOperation(
            id, kind, target, name, _one_of(*RULE_TYPES)(values["kind"])
        )
    type = _one_of(*CHANNEL_TYPES)(values["kind"])
    parent = None if values["parent"] is None else _reference(values["parent"])
    if type == CATEGORY and parent is not None:
        raise PikitError("invalid")
    return CreateOperation(
        id, kind, target, name, type, parent, _flag(values["synced"])
    )


_ACTIONS = {
    "channel": ("set", "move", "create", "delete"),
    "role": ("set", "move", "create", "delete"),
    "rule": ("set", "create", "delete"),
    # There is only one of each in a server, with its ID.
    "server": ("set",),
    "onboarding": ("set",),
}


def _operation(data: Any) -> Operation:
    if not isinstance(data, dict) or data.get("type") not in _ACTIONS:
        raise PikitError("invalid")
    action = str(data.get("action"))
    fields = {
        "set": {"path", "from", "to"},
        "move": {"from", "to"},
        "create": {"values"},
        "delete": {"from"},
    }.get(action if action in _ACTIONS[data["type"]] else "")
    if fields is None or set(data) != {"id", "action", "type", "target"} | fields:
        raise PikitError("invalid")
    id, kind = data["id"], data["type"]
    if not isinstance(id, str) or not _ID.fullmatch(id):
        raise PikitError("invalid")
    if data["action"] == "create":
        return _create(id, kind, data)
    target = _reference(data["target"])
    if data["action"] == "delete":
        digest = data["from"]
        if target < 0 or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise PikitError("invalid")
        return DeleteOperation(id, kind, target, digest)
    if data["action"] == "move":
        before, after = (
            _place(data[key], is_role=kind == "role") for key in ("from", "to")
        )
        if target in (after.after, after.parent):
            raise PikitError("invalid")
        return MoveOperation(id, kind, target, before, after)
    check = _validator(kind, data["path"])
    return SetOperation(
        id, kind, target, data["path"], check(data["from"]), check(data["to"])
    )


def _references(operation: Operation) -> set[int]:
    """What has to exist for a change, apart from what it changes."""
    if isinstance(operation, MoveOperation):
        found = {operation.after.parent, operation.after.after}
    elif isinstance(operation, CreateOperation):
        found = {operation.parent}
    elif isinstance(operation, SetOperation):
        found = {
            operation.subject,
            *(id for _, id in operation.references(operation.after)),
        }
    else:
        found = set()
    return {id for id in found if id is not None}


def _connected(operations: Sequence[Operation]) -> bool:
    """Whether everything new is created once, and nothing uses what is deleted."""
    created: dict[int, CreateOperation] = {}
    for item in operations:
        if isinstance(item, CreateOperation):
            if item.target in created:
                return False
            created[item.target] = item
    deleted = {item.target for item in operations if isinstance(item, DeleteOperation)}
    for item in operations:
        needed = _references(item)
        if any(id < 0 and id not in created for id in needed | {item.target}):
            return False
        if item.target < 0 and created[item.target].type != item.type:
            return False
        if isinstance(item, DeleteOperation):
            continue
        if isinstance(item, SetOperation) and any(
            id in deleted or (id < 0 and created[id].type != kind)
            for kind, id in item.references(item.after)
        ):
            return False
        # Something can be left after what is going to be deleted, as that is done at the end.
        if item.target in deleted or (
            (item.after.parent if isinstance(item, MoveOperation) else None) in deleted
            or (isinstance(item, CreateOperation) and item.parent in deleted)
            or (isinstance(item, SetOperation) and item.subject in deleted)
        ):
            return False
        if isinstance(item, CreateOperation) and (item.parent or 0) < 0:
            parent = created[item.parent or 0]
            if parent.type != "channel" or parent.kind != CATEGORY:
                return False
    return True


def parse(data: Any, schema: int = SCHEMA) -> list[Operation]:
    """Read the operations of a proposal, which the dashboard wrote.

    Raises
    ------
    PikitError
        They are not valid. Nothing unknown is ignored.
    """
    if schema != SCHEMA or not isinstance(data, list) or len(data) > MAX_OPERATIONS:
        raise PikitError("invalid")
    if len(json.dumps(data, ensure_ascii=False).encode()) > MAX_BYTES:
        raise PikitError("invalid")
    found = [_operation(item) for item in data]
    if len({item.id for item in found}) != len(found):
        raise PikitError("invalid")
    if len({(item.type, item.target, item.path) for item in found}) != len(found):
        raise PikitError("invalid")
    if not _connected(found):
        raise PikitError("invalid")
    return found


def parse_one(data: Any) -> Operation:
    """Read an operation by itself, which was already checked with the rest."""
    return _operation(data)


def resolve(operation: Operation, ids: Mapping[int, int]) -> Operation:
    """Use the real IDs of what has already been created."""

    def real(id: int | None) -> int | None:
        return None if id is None else ids.get(id, id)

    target = ids.get(operation.target, operation.target)
    match operation:
        case SetOperation(subject=int() as subject) if subject in ids:
            _, _, permission = operation.path.split(".")
            path = f"overwrites.{ids[subject]}.{permission}"
            return replace(operation, target=target, path=path)
        case SetOperation(type=type, path=path, before=before, after=after):

            def known(_: str, id: int) -> int:
                return ids.get(id, id)

            return replace(
                operation,
                target=target,
                before=swap(type, path, before, known),
                after=swap(type, path, after, known),
            )
        case MoveOperation(before=before, after=after):
            return replace(
                operation,
                target=target,
                before=Place(real(before.parent), real(before.after)),
                after=Place(real(after.parent), real(after.after)),
            )
        case CreateOperation(parent=parent):
            return replace(operation, target=target, parent=real(parent))
    return replace(operation, target=target)


def dump(operations: Iterable[Operation]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in operations]


def to_json(value: Any) -> Any:
    """A value of an operation, as it is saved."""
    return value.to_dict() if isinstance(value, Place) else value


def creation_order(type: str, kind: int | None) -> int:
    """The roles first, and then the categories, because the channels and the rules need them."""
    if type == "channel":
        return 1 if kind == CATEGORY else 2
    return 0 if type == "role" else 3


def opposite(changes: Sequence[tuple[str, int, str, Any, Any]]) -> list[Operation]:
    """The operations that undo some changes, given in the order in which they were made.

    Each one has the type, the target, the path, the value before and the value after. The places
    before moving things are the ones that they had before moving any of them. What was created is
    deleted, and what was deleted is created again, although it is not the same one anymore.
    """
    net: dict[tuple[str, int, str], tuple[Any, Any]] = {}
    created = {target for _, target, path, _, _ in changes if path == "create"}
    for kind, target, path, before, after in changes:
        if target in created and path != "create":
            continue  # it goes away with it
        first, _ = net.get((kind, target, path), (before, after))
        net[kind, target, path] = first, after
    pending = {
        key: value
        for key, value in net.items()
        if value[0] != value[1] and key[2] not in ("create", "delete")
    }
    found: list[Operation] = []

    def id() -> str:
        return f"op{len(found) + 1}"

    # The categories first, as the channels that are created again can need them.
    deleted = sorted(
        ((key, before) for key, (before, _) in net.items() if key[2] == "delete"),
        key=lambda item: creation_order(item[0][0], item[1]["kind"]),
    )
    new = {target: -n for n, ((_, target, _), _) in enumerate(deleted, 1)}

    def again(_: str, id: int) -> int | None:
        # What is deleted now cannot be used, and what is created again has another ID.
        return None if id in created else new.get(id, id)

    def change(kind: str, target: int, path: str, before: Any, after: Any) -> None:
        after = swap(kind, path, after, again)
        found.append(SetOperation(id(), kind, target, path, before, after))

    moves: list[tuple[str, int, Place, Place]] = []
    for (kind, target, _), old in deleted:
        made = new[target]
        parent, after = (
            None if old["place"][key] is None else from_key(old["place"][key])
            for key in ("parent", "after")
        )
        found.append(
            CreateOperation(
                id(), kind, made, old["name"], old["kind"], new.get(parent or 0, parent)
            )
        )
        defaults = {
            "role": ROLE_DEFAULTS,
            "channel": CHANNEL_DEFAULTS,
            "rule": RULE_DEFAULTS,
        }[kind]
        for path, value in old["settings"].items():
            if path == "tags":
                value = [{**tag, "id": None} for tag in value]
            if value != defaults[path] and value != "image":
                change(kind, made, path, defaults[path], value)
        for name in old["permissions"]:
            change(kind, made, f"permissions.{name}", False, True)
        for subject, permissions in old["overwrites"].items():
            who = to_key(new.get(int(subject), int(subject)))
            for name, value in permissions.items():
                change(kind, made, f"overwrites.{who}.{name}", "inherit", value)
        if kind == "rule":
            continue
        # Where it goes when it is created is not known here, only that it is at the end.
        moves.append((kind, target, Place(parent, None), Place(parent, after)))
        for row in old["children"]:
            previous = None
            for child in map(int, row):
                place = Place(target, previous)
                moves.append((kind, child, Place(None, None), place))
                previous = child
    for (kind, target, path), (before, after) in pending.items():
        if path != PLACE:
            change(kind, target, path, after, before)

    # Something goes back after what was before it, so that one has to be back first.
    for kind, target, now, place in moves:
        pending.setdefault((kind, target, PLACE), (place, now))
    done: set[tuple[str, int, str]] = set()

    def restore(key: tuple[str, int, str]) -> None:
        if key in done:
            return
        done.add(key)
        kind, target, _ = key
        before, after = pending[key]
        if (neighbour := (kind, before.after, PLACE)) in pending:
            restore(neighbour)
        before, after = (
            Place(new.get(p.parent or 0, p.parent), new.get(p.after or 0, p.after))
            for p in (before, after)
        )
        # What was next to it can be one of the things that are deleted now.
        if before.after in created:
            before = Place(before.parent, None)
        found.append(MoveOperation(id(), kind, new.get(target, target), after, before))

    for key in pending:
        if key[2] == PLACE:
            restore(key)
    # Deleting a category would leave its channels out if they were not moved before.
    for (kind, target, path), (_, after) in net.items():
        if path == "create":
            found.append(DeleteOperation(id(), kind, target, after["digest"]))
    # What a role had in the channels goes last, as there can be too much of it.
    for (_, target, _), old in deleted:
        for channel, permissions in old["channels"].items():
            if int(channel) in new or int(channel) in created:
                continue
            for name, value in permissions.items():
                path = f"overwrites.{to_key(new[target])}.{name}"
                change("channel", int(channel), path, "inherit", value)
    return found


# -- comparing them


def is_rewritten(path: str) -> bool:
    """Whether Discord can save a text in a different way than it was written."""
    return path in ("name", "topic", "message")


def same(path: str, first: Any, second: Any, channel_type: int | None = None) -> bool:
    """Whether two values are the same one for Discord.

    It writes the names of text channels in lowercase and with hyphens, so "My Chat" is "my-chat".
    """
    if path == "name":
        return _written(first, channel_type) == _written(second, channel_type)
    if path == "topic":
        return first.strip() == second.strip()
    if path == "tags":
        # Discord gives an ID to the new ones.
        return [{**tag, "id": None} for tag in first or ()] == [
            {**tag, "id": None} for tag in second or ()
        ]
    if path == "questions":
        return _questions(first) == _questions(second)
    if path in _UNSORTED and first is not None and second is not None:
        return sorted(first) == sorted(second)
    return first == second


_UNSORTED = frozenset(
    {
        "words",
        "patterns",
        "presets",
        "allowed",
        "exempt_roles",
        "exempt_channels",
        "channels",
    }
)
"""The lists whose order does not matter."""


def _questions(value: Any) -> Any:
    """Without what Discord decides: the IDs, and the order of what each answer gives."""
    return [
        {
            **question,
            "id": None,
            "answers": [
                {
                    **answer,
                    "id": None,
                    "roles": sorted(answer["roles"]),
                    "channels": sorted(answer["channels"]),
                }
                for answer in question["answers"]
            ],
        }
        for question in value or ()
    ]


def _written(name: str, channel_type: int | None) -> str:
    if channel_type not in _LOWERCASE:
        return " ".join(name.split())
    return "-".join(name.lower().split())
