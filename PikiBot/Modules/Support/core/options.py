"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Any, Literal

import msgspec

__all__ = (
    "MAX_CHOICES",
    "MAX_FIELDS",
    "MAX_LONG",
    "MAX_SHORT",
    "MAX_SUBJECT",
    "Field",
    "Notice",
    "Options",
    "Priority",
    "Target",
    "dump_options",
    "is_emoji",
    "load_options",
)

# A form of Discord has 5 fields at most, and the first one is always the subject.
MAX_FIELDS = 4
MAX_CHOICES = 25
MAX_SUBJECT = 100
MAX_SHORT = 200
MAX_LONG = 700
"""A message has 4000 characters at most, so all the answers fit in the first one of the ticket."""
_CUSTOM_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,20}>")


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Notice(StrEnum):
    """What can be announced in the channel of the support team."""

    NEW = "new"
    ESCALATED = "escalated"
    URGENT = "urgent"
    OVERDUE = "overdue"
    CLOSED = "closed"


type Id = Annotated[int, msgspec.Meta(ge=1, le=2**63 - 1)]
type OptionalId = Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)]
type Roles = Annotated[list[Id], msgspec.Meta(max_length=10)]
type Minutes = Annotated[int, msgspec.Meta(ge=0, le=90 * 1440)]


class Field(msgspec.Struct, frozen=True, omit_defaults=True):
    """A question of the form."""

    label: Annotated[str, msgspec.Meta(min_length=1, max_length=45)]
    kind: Literal["short", "long", "choice", "choices"] = "short"
    required: bool = True
    description: Annotated[str, msgspec.Meta(max_length=100)] = ""
    min_length: Annotated[int, msgspec.Meta(ge=0, le=MAX_LONG)] = 0
    options: Annotated[
        list[Annotated[str, msgspec.Meta(min_length=1, max_length=100)]],
        msgspec.Meta(max_length=MAX_CHOICES),
    ] = []

    @property
    def is_choice(self) -> bool:
        return self.kind in ("choice", "choices")

    @property
    def max_length(self) -> int:
        return MAX_LONG if self.kind == "long" else MAX_SHORT

    @property
    def is_usable(self) -> bool:
        """Whether Discord would accept it."""
        if self.is_choice:
            return 0 < len(self.options) == len(set(self.options))
        return self.min_length <= self.max_length


class Target(msgspec.Struct, frozen=True, omit_defaults=True):
    """How many minutes the team has. Zero is no limit."""

    response: Minutes = 0
    resolution: Minutes = 0


class Options(msgspec.Struct, omit_defaults=True):
    """Everything that can be customized in a department. The dashboard writes this JSON."""

    fields: Annotated[list[Field], msgspec.Meta(max_length=MAX_FIELDS)] = []
    welcome: Annotated[str, msgspec.Meta(max_length=300)] = ""
    priority: Priority = Priority.NORMAL
    max_open: Annotated[int, msgspec.Meta(ge=1, le=20)] = 2
    """Tickets that someone can have open at the same time in the department."""
    required_roles: Roles = []
    blocked_roles: Roles = []
    assign: Literal["manual", "round_robin", "least_active"] = "manual"
    invite_agents: bool = True
    """Whether every agent is added to the threads, instead of joining the ones they want."""
    notify_channel: OptionalId = 0
    notify_role: OptionalId = 0
    notify: list[Notice] = msgspec.field(
        default_factory=lambda: [Notice.NEW, Notice.ESCALATED, Notice.OVERDUE]
    )
    targets: dict[Priority, Target] = {}
    escalate: bool = False
    """Whether a ticket is escalated when a target is not met."""
    auto_close_days: Annotated[int, msgspec.Meta(ge=0, le=60)] = 3
    """Days without an answer of the requester until the ticket is closed. Zero is never."""
    retention_days: Annotated[int, msgspec.Meta(ge=1, le=365)] = 30
    """Days that the conversation is kept in the database after closing the ticket."""


def is_emoji(text: str) -> bool:
    """Whether Discord would accept it in a button. Discord decides which Unicode emojis exist."""
    if _CUSTOM_EMOJI.fullmatch(text):
        return True
    return (
        0 < len(text) <= 16
        and all(ord(char) > 0xA8 or char in "#*0123456789" for char in text)
        and not text.isalnum()
    )


def load_options(data: Any) -> Options:
    """Read the options of a row. Invalid ones are ignored, so that the department keeps working."""
    try:
        return msgspec.convert(data, Options, strict=False)
    except msgspec.ValidationError:
        options = Options()
        for name in Options.__struct_fields__:
            if isinstance(data, dict) and name in data:
                try:
                    valid = msgspec.convert({name: data[name]}, Options, strict=False)
                except msgspec.ValidationError:
                    continue
                setattr(options, name, getattr(valid, name))
        return options


def dump_options(options: Options) -> dict[str, Any]:
    return msgspec.to_builtins(options)
