"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What each server can configure. The dashboard can also change it, so everything is checked again
# when it is read.
from __future__ import annotations

import logging
import re
from enum import StrEnum

import msgspec

_log = logging.getLogger(__name__)

MAX_ROLES = 10
MAX_VOTES = 100
_RULE = re.compile(r"off|(\d{1,3})(%?)")


class Artwork(StrEnum):
    """How the artwork of the song is shown."""

    SMALL = "small"
    LARGE = "large"
    HIDDEN = "hidden"


class PanelOptions(msgspec.Struct, kw_only=True, frozen=True):
    """What the player shows."""

    artwork: Artwork = Artwork.SMALL
    color: int | None = None
    """The color, or ``None`` to use the one of the source of the song."""
    bar: bool = True
    requester: bool = True
    upcoming: bool = True
    volume: bool = True
    repost: bool = False
    """Whether every song sends the player again, so that it is the last message."""


class GuildOptions(msgspec.Struct, kw_only=True, frozen=True):
    """The settings of a server. The default ones are used if it did not change them."""

    dj_roles: frozenset[int] = frozenset()
    skip_votes: str = "50%"
    previous_votes: str = "50%"
    panel: PanelOptions = PanelOptions()


def is_rule(text: str) -> bool:
    """Whether a number of votes is valid: ``off``, ``50%`` or ``3``."""
    found = _RULE.fullmatch(text)
    return found is not None and (text == "off" or 1 <= int(found[1]) <= MAX_VOTES)


def votes_needed(rule: str, listeners: int) -> int:
    """How many votes are needed. With one, whoever asks for it is enough."""
    if rule == "off" or not is_rule(rule):
        return 1
    if rule.endswith("%"):
        # Rounded up, so that half of three people is two.
        needed = -(-listeners * int(rule[:-1]) // 100)
    else:
        needed = int(rule)
    return max(min(needed, listeners), 1)


def load_panel(data: object) -> PanelOptions:
    """Read the options of the player. The default ones are used if they are not valid."""
    try:
        return msgspec.convert(data, PanelOptions)
    except msgspec.ValidationError as error:
        _log.warning("Invalid options of the music player: %s", error)
        return PanelOptions()
