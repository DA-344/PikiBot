"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from typing import Annotated, Any

import msgspec

from .durations import DAY, MAX_DURATION

__all__ = (
    "CHOICES",
    "COLOR",
    "EMOJI",
    "MAX_AMOUNT",
    "MAX_CHANNELS",
    "MAX_ROLES",
    "MAX_TICKETS",
    "MAX_WINNERS",
    "MAX_WIN_ROLES",
    "Options",
    "Perk",
    "dump_options",
    "is_emoji",
    "load_options",
)

COLOR = 0xD69660
EMOJI = "🎉"
MAX_WINNERS = 50
MAX_ROLES = 10
MAX_CHANNELS = 10
MAX_AMOUNT = 100_000
MAX_WIN_ROLES = 5
MAX_TICKETS = 100
CHOICES = (
    "required_roles",
    "boosting",
    "tag",
    "messages",
    "voice",
    "member_days",
)
"""The requirements that can be alternatives of each other. The others are limits, such as the roles
that cannot enter, and almost everybody would meet them."""
_CUSTOM_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,20}>")

type Id = Annotated[int, msgspec.Meta(ge=1, le=2**63 - 1)]
type Roles = Annotated[list[Id], msgspec.Meta(max_length=MAX_ROLES)]
type Days = Annotated[int, msgspec.Meta(ge=0, le=3650)]


class Perk(msgspec.Struct, frozen=True):
    """What the members with a role get. If someone has several roles, they are added up."""

    role: Id
    tickets: Annotated[int, msgspec.Meta(ge=0, le=MAX_TICKETS)] = 0
    claim: Annotated[int, msgspec.Meta(ge=0, le=30 * DAY)] = 0
    """Extra seconds to claim the prize."""


class Options(msgspec.Struct, omit_defaults=True):
    """Everything that can be customized. Its JSON is also written by the dashboard."""

    drop: bool = False
    """Whether the first ones to press the button win, instead of drawing them at the end."""
    # Who can enter
    required_roles: Roles = []
    required_all: bool = False
    blocked_roles: Roles = []
    bypass_roles: Roles = []
    match_any: bool = False
    """Whether meeting one of ``CHOICES`` is enough. The other requirements are always needed."""
    messages: Annotated[int, msgspec.Meta(ge=0, le=MAX_AMOUNT)] = 0
    """Messages to send in the server after the giveaway starts."""
    message_channels: Annotated[list[Id], msgspec.Meta(max_length=MAX_CHANNELS)] = []
    """Where the messages count. Anywhere if it is empty."""
    voice: Annotated[int, msgspec.Meta(ge=0, le=MAX_AMOUNT)] = 0
    """Minutes in voice channels, with someone else, after the giveaway starts."""
    member_days: Days = 0
    account_days: Days = 0
    win_days: Days = 0
    """Days without having won in this server."""
    boosting: bool = False
    tag: bool = False
    """Whether they have to wear the tag of the server next to their name."""
    perks: Annotated[list[Perk], msgspec.Meta(max_length=MAX_ROLES)] = []
    # Winners
    win_roles: Annotated[list[Id], msgspec.Meta(max_length=MAX_WIN_ROLES)] = []
    claim: Annotated[int, msgspec.Meta(ge=0, le=30 * DAY)] = 0
    """Seconds to claim the prize. Zero if it does not have to be claimed."""
    dm: bool = True
    win_message: Annotated[str, msgspec.Meta(max_length=1000)] = ""
    # Appearance
    color: Annotated[int, msgspec.Meta(ge=0, le=0xFFFFFF)] = COLOR
    emoji: Annotated[str, msgspec.Meta(max_length=64)] = EMOJI
    image: Annotated[str, msgspec.Meta(max_length=500)] = ""
    ping_role: Annotated[int, msgspec.Meta(ge=0, le=2**63 - 1)] = 0
    wait: Annotated[int, msgspec.Meta(ge=0, le=MAX_DURATION)] = 0
    """Seconds before the end when people can no longer enter. Zero if they can until it ends. It is
    counted from the end so that pausing a giveaway moves both dates."""
    repeat: Annotated[int, msgspec.Meta(ge=0, le=MAX_DURATION)] = 0
    """Seconds between the start of a giveaway and the next one. Zero if it does not repeat."""

    @property
    def any_of(self) -> bool:
        """Whether there are several requirements and only one is needed."""
        return self.match_any and sum(bool(getattr(self, n)) for n in CHOICES) > 1

    def tickets(self, roles: set[int]) -> int:
        """How many times someone with these roles is in the draw."""
        return 1 + sum(perk.tickets for perk in self.perks if perk.role in roles)

    def claim_seconds(self, roles: set[int]) -> int:
        """How long someone with these roles has to claim the prize."""
        if not self.claim:
            return 0
        return self.claim + sum(perk.claim for perk in self.perks if perk.role in roles)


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
    """Read the options of a row. Invalid ones are ignored, so that a giveaway can always go on."""
    try:
        options = msgspec.convert(data, Options, strict=False)
    except msgspec.ValidationError:
        options = Options()
        for name in Options.__struct_fields__:
            if isinstance(data, dict) and name in data:
                try:
                    valid = msgspec.convert({name: data[name]}, Options, strict=False)
                except msgspec.ValidationError:
                    continue
                setattr(options, name, getattr(valid, name))
    # Discord would reject the whole message.
    if not is_emoji(options.emoji):
        options.emoji = EMOJI
    if not re.fullmatch(r"https?://\S+", options.image):
        options.image = ""
    return options


def dump_options(options: Options) -> dict[str, Any]:
    return msgspec.to_builtins(options)
