"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Final

import rcrd

__all__ = ("ELEVATED_PERMISSIONS",)

_P = rcrd.Permissions

ELEVATED_PERMISSIONS: Final = (
    _P.ADMINISTRATOR
    | _P.MANAGE_GUILD
    | _P.MANAGE_ROLES
    | _P.MANAGE_CHANNELS
    | _P.MANAGE_WEBHOOKS
    | _P.MANAGE_MESSAGES
    | _P.MANAGE_THREADS
    | _P.MANAGE_NICKNAMES
    | _P.MANAGE_EVENTS
    | _P.MANAGE_GUILD_EXPRESSIONS
    | _P.KICK_MEMBERS
    | _P.BAN_MEMBERS
    | _P.MODERATE_MEMBERS
    | _P.MUTE_MEMBERS
    | _P.DEAFEN_MEMBERS
    | _P.MOVE_MEMBERS
    | _P.MENTION_EVERYONE
    | _P.VIEW_AUDIT_LOG
)
"""Permissions used to moderate a server. The bot should never give a role with any of them by itself."""
