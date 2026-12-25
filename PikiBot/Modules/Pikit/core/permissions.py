"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The permissions of Discord by name, which is how the proposals have them. Nothing here knows about
# rcrd: a test compares them.
from __future__ import annotations

__all__ = ("CHANNEL", "ELEVATED", "PERMISSIONS", "bit", "has")

PERMISSIONS = {
    "create_instant_invite": 1 << 0,
    "kick_members": 1 << 1,
    "ban_members": 1 << 2,
    "administrator": 1 << 3,
    "manage_channels": 1 << 4,
    "manage_guild": 1 << 5,
    "add_reactions": 1 << 6,
    "view_audit_log": 1 << 7,
    "priority_speaker": 1 << 8,
    "stream": 1 << 9,
    "view_channel": 1 << 10,
    "send_messages": 1 << 11,
    "send_tts_messages": 1 << 12,
    "manage_messages": 1 << 13,
    "embed_links": 1 << 14,
    "attach_files": 1 << 15,
    "read_message_history": 1 << 16,
    "mention_everyone": 1 << 17,
    "use_external_emojis": 1 << 18,
    "view_guild_insights": 1 << 19,
    "connect": 1 << 20,
    "speak": 1 << 21,
    "mute_members": 1 << 22,
    "deafen_members": 1 << 23,
    "move_members": 1 << 24,
    "use_vad": 1 << 25,
    "change_nickname": 1 << 26,
    "manage_nicknames": 1 << 27,
    "manage_roles": 1 << 28,
    "manage_webhooks": 1 << 29,
    "manage_guild_expressions": 1 << 30,
    "use_application_commands": 1 << 31,
    "request_to_speak": 1 << 32,
    "manage_events": 1 << 33,
    "manage_threads": 1 << 34,
    "create_public_threads": 1 << 35,
    "create_private_threads": 1 << 36,
    "use_external_stickers": 1 << 37,
    "send_messages_in_threads": 1 << 38,
    "use_embedded_activities": 1 << 39,
    "moderate_members": 1 << 40,
    "view_creator_monetization_analytics": 1 << 41,
    "use_soundboard": 1 << 42,
    "create_guild_expressions": 1 << 43,
    "create_events": 1 << 44,
    "use_external_sounds": 1 << 45,
    "send_voice_messages": 1 << 46,
    "set_voice_channel_status": 1 << 48,
    "send_polls": 1 << 49,
    "use_external_apps": 1 << 50,
    "pin_messages": 1 << 51,
    "bypass_slowmode": 1 << 52,
}

_ONLY_IN_ROLES = {
    "administrator",
    "ban_members",
    "change_nickname",
    "create_guild_expressions",
    "kick_members",
    "manage_guild",
    "manage_guild_expressions",
    "manage_nicknames",
    "moderate_members",
    "view_audit_log",
    "view_creator_monetization_analytics",
    "view_guild_insights",
}
CHANNEL = frozenset(PERMISSIONS) - _ONLY_IN_ROLES
"""The ones that can be allowed or denied in a channel."""

ELEVATED = frozenset(
    {
        "administrator",
        "ban_members",
        "deafen_members",
        "kick_members",
        "manage_channels",
        "manage_events",
        "manage_guild",
        "manage_guild_expressions",
        "manage_messages",
        "manage_nicknames",
        "manage_roles",
        "manage_threads",
        "manage_webhooks",
        "mention_everyone",
        "moderate_members",
        "move_members",
        "mute_members",
        "view_audit_log",
    }
)
"""The ones used to moderate a server, which are the ``ELEVATED_PERMISSIONS`` of Core."""


def bit(name: str) -> int:
    return PERMISSIONS[name]


def has(permissions: int, *names: str) -> bool:
    return all(permissions & PERMISSIONS[name] for name in names)
