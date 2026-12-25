"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The settings of the server, AutoMod and the onboarding: how rcrd has them, and how to send them.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import rcrd

from . import state
from .operations import RULE_SETTINGS, Operation, SetOperation

__all__ = (
    "onboarding",
    "onboarding_changes",
    "rule",
    "rule_changes",
    "rule_creation",
    "server_changes",
    "server_settings",
)

_FIELDS = {
    "name": "name",
    "description": "description",
    "verification": "verification_level",
    "notifications": "default_message_notifications",
    "media_filter": "explicit_content_filter",
    "afk_channel": "afk_channel_id",
    "afk_timeout": "afk_timeout",
    "system_channel": "system_channel_id",
    "progress_bar": "premium_progress_bar_enabled",
    "rules_channel": "rules_channel_id",
    "updates_channel": "public_updates_channel_id",
    "safety_channel": "safety_alerts_channel_id",
    "locale": "preferred_locale",
}
"""How rcrd calls what can be changed in a server."""
_CHANNELS = frozenset(path for kind, path in state.REFERENCES if kind == "server")
_MUTED = {
    "welcome": 1 << 0,
    "boosts": 1 << 1,
    "tips": 1 << 2,
    "welcome_replies": 1 << 3,
}
"""The messages of Discord in the system channel. In Discord, the flag turns each one off."""
_BLOCK, _ALERT, _TIMEOUT, _QUARANTINE = 1, 2, 3, 4
_TRIGGER = ("words", "patterns", "presets", "allowed", "mention_limit", "raids")
_ACTIONS = ("block", "message", "alert", "timeout")


def _ids(found: Sequence[int]) -> list[str]:
    # In the same order every time, because Discord does not give them any.
    return [str(id) for id in sorted(found)]


# -- the server


def server_settings(guild: rcrd.Guild) -> dict[str, Any]:
    flags = int(guild.system_channel_flags)
    found: dict[str, Any] = {}
    for path, attribute in _FIELDS.items():
        value = getattr(guild, attribute)
        if path == "name":
            continue
        if path in _CHANNELS:
            found[path] = None if value is None else str(value)
        elif path == "description":
            found[path] = value or ""
        elif path == "progress_bar":
            found[path] = bool(value)
        else:
            found[path] = str(value) if path == "locale" else int(value)
    return found | {path: not flags & bit for path, bit in _MUTED.items()}


def server_changes(
    guild: rcrd.Guild, operations: Sequence[Operation]
) -> dict[str, Any]:
    """What to send to edit the server."""
    sent: dict[str, Any] = {}
    for item in operations:
        if not isinstance(item, SetOperation):
            continue
        if item.path in _MUTED:
            flags = sent.get("system_channel_flags", int(guild.system_channel_flags))
            bit = _MUTED[item.path]
            sent["system_channel_flags"] = flags & ~bit if item.after else flags | bit
        else:
            value = item.after
            if item.path in _CHANNELS and value is not None:
                value = int(value)
            sent[_FIELDS[item.path]] = value
    return sent


# -- AutoMod


def rule(found: rcrd.AutoModerationRule) -> state.Rule:
    kind, data = int(found.trigger_type), found.trigger_metadata
    actions = {int(action.kind): action.metadata for action in found.actions}
    block, alert = actions.get(_BLOCK), actions.get(_ALERT)
    timeout = actions.get(_TIMEOUT)
    settings = {
        "enabled": found.enabled,
        "words": sorted(data.keyword_filter),
        "patterns": sorted(data.regex_patterns),
        "presets": sorted(int(item) for item in data.presets),
        "allowed": sorted(data.allow_list),
        "mention_limit": data.mention_total_limit or 0,
        "raids": bool(data.mention_raid_protection_enabled),
        "block": block is not None or _QUARANTINE in actions,
        "message": (block and block.custom_message) or "",
        "alert": str(alert.channel_id) if alert and alert.channel_id else None,
        "timeout": (timeout and timeout.duration_seconds) or 0,
        "exempt_roles": _ids(found.exempt_roles),
        "exempt_channels": _ids(found.exempt_channels),
    }
    return state.Rule(
        found.id,
        found.name,
        kind,
        {path: v for path, v in settings.items() if kind in RULE_SETTINGS[path][0]},
    )


def _trigger(kind: int, settings: Mapping[str, Any]) -> dict[str, Any]:
    if kind == state.PRESETS:
        return {"presets": settings["presets"], "allow_list": settings["allowed"]}
    if kind == state.MENTIONS:
        return {
            "mention_total_limit": settings["mention_limit"],
            "mention_raid_protection_enabled": settings["raids"],
        }
    if kind == state.SPAM:
        return {}
    return {
        "keyword_filter": settings["words"],
        "regex_patterns": settings["patterns"],
        "allow_list": settings["allowed"],
    }


def _actions(kind: int, settings: Mapping[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if settings["block"] and kind == state.PROFILES:
        found.append({"type": _QUARANTINE, "metadata": {}})
    elif settings["block"]:
        message = settings["message"]
        found.append(
            {"type": _BLOCK, "metadata": {"custom_message": message} if message else {}}
        )
    if settings["alert"] is not None:
        found.append({"type": _ALERT, "metadata": {"channel_id": settings["alert"]}})
    if settings.get("timeout"):
        metadata = {"duration_seconds": settings["timeout"]}
        found.append({"type": _TIMEOUT, "metadata": metadata})
    return found


def _merged(current: state.Rule, operations: Sequence[Operation]) -> dict[str, Any]:
    return {**current.settings} | {
        item.path: item.after for item in operations if isinstance(item, SetOperation)
    }


def rule_changes(
    current: state.Rule, operations: Sequence[Operation]
) -> dict[str, Any]:
    """What to send to edit a rule. Discord replaces each group of settings completely."""
    settings = _merged(current, operations)
    paths = {item.path for item in operations}
    sent: dict[str, Any] = {
        path: settings[path] for path in ("name", "enabled") if path in paths
    }
    if not paths.isdisjoint(_TRIGGER):
        sent["trigger_metadata"] = _trigger(current.kind, settings)
    if not paths.isdisjoint(_ACTIONS):
        sent["actions"] = _actions(current.kind, settings)
    for path in ("exempt_roles", "exempt_channels"):
        if path in paths:
            sent[path] = [int(id) for id in settings[path]]
    return sent


def rule_creation(new: state.Rule, operations: Sequence[Operation]) -> dict[str, Any]:
    """What to send to create a rule."""
    settings = _merged(new, operations)
    is_profile = new.kind == state.PROFILES
    return {
        "name": new.name,
        "trigger_type": new.kind,
        "actions": _actions(new.kind, settings),
        "event_type": 2 if is_profile else 1,
        "trigger_metadata": _trigger(new.kind, settings) or None,
        "enabled": settings["enabled"],
        "exempt_roles": [int(id) for id in settings["exempt_roles"]],
        "exempt_channels": [int(id) for id in settings["exempt_channels"]],
    }


# -- the onboarding


def onboarding(found: rcrd.Onboarding) -> dict[str, Any]:
    def emoji(value: rcrd.Emoji | None) -> str:
        if value is None:
            return ""
        return str(value.id) if value.id else value.name or ""

    return {
        "enabled": found.enabled,
        "advanced": int(found.mode) == 1,
        "channels": _ids(found.default_channel_ids),
        "questions": [
            {
                "id": str(prompt.id),
                "title": prompt.title,
                "kind": int(prompt.kind),
                "single": prompt.single_select,
                "required": prompt.required,
                "shown": prompt.in_onboarding,
                "answers": [
                    {
                        "id": None if option.id is None else str(option.id),
                        "title": option.title,
                        "description": option.description or "",
                        "emoji": emoji(option.emoji),
                        "roles": _ids(option.role_ids),
                        "channels": _ids(option.channel_ids),
                    }
                    for option in prompt.options
                ],
            }
            for prompt in found.prompts
        ],
    }


def onboarding_changes(
    current: Mapping[str, Any], operations: Sequence[Operation]
) -> dict[str, Any]:
    """What to send to edit the onboarding."""
    sent: dict[str, Any] = {}
    for item in operations:
        if not isinstance(item, SetOperation):
            continue
        if item.path == "enabled":
            sent["enabled"] = item.after
        elif item.path == "advanced":
            sent["mode"] = int(item.after)
        elif item.path == "channels":
            sent["default_channel_ids"] = [int(id) for id in item.after]
        else:
            sent["prompts"] = _prompts(current["questions"], item.after)
    return sent


def _prompts(old: Sequence[Any], new: Sequence[Any]) -> list[dict[str, Any]]:
    questions = {question["id"] for question in old}
    answers = {answer["id"] for question in old for answer in question["answers"]}

    def prompt(number: int, question: Mapping[str, Any]) -> dict[str, Any]:
        id = question["id"]
        return {
            # Discord asks for one in the new ones too, and then gives them another.
            "id": id if id in questions - {None} else str(number),
            "type": question["kind"],
            "title": question["title"],
            "single_select": question["single"],
            "required": question["required"],
            "in_onboarding": question["shown"],
            "options": [option(answer) for answer in question["answers"]],
        }

    def option(answer: Mapping[str, Any]) -> dict[str, Any]:
        id, emoji = answer["id"], answer["emoji"]
        return {
            **({"id": id} if id in answers - {None} else {}),
            "title": answer["title"],
            "description": answer["description"] or None,
            "role_ids": answer["roles"],
            "channel_ids": answer["channels"],
            "emoji_id": emoji if emoji.isdecimal() else None,
            "emoji_name": None if emoji.isdecimal() else emoji or None,
            "emoji_animated": False,
        }

    return [prompt(number, question) for number, question in enumerate(new, 1)]
