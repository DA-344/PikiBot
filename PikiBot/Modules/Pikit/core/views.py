"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What people see in Discord. For now it only shows: proposals are edited and applied in the dashboard.
from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import rcrd

from .errors import ERRORS, PikitError
from .operations import (
    PLACE,
    CreateOperation,
    DeleteOperation,
    Operation,
    SetOperation,
    to_json,
)
from .state import CATEGORY, REFERENCES, STAGE, VOICE, to_key
from .store import HistoryInfo, ProposalInfo, Status

type Parts = list[rcrd.MessageComponent]

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
NO_PINGS: dict[str, Any] = {"parse": []}
COLOR = 0x5865F2
ERROR_COLOR = 0xD83C3E
MAX_SHOWN = 15

STATUS = {
    Status.DRAFT: ("📝", "Draft", 0x747B8E),
    Status.REVIEW: ("👀", "Waiting for review", 0x2DC770),
    Status.SCHEDULED: ("🕒", "Scheduled", COLOR),
    Status.APPLYING: ("⏳", "Applying", 0xF2A33A),
    Status.APPLIED: ("✅", "Applied", 0x2DC770),
    Status.PARTIAL: ("⚠️", "Partly applied", 0xF2A33A),
    Status.FAILED: ("❌", "Not applied", ERROR_COLOR),
    Status.CANCELLED: ("🚫", "Closed", 0x747B8E),
}
_MARKDOWN = re.compile(r"([\\*_~`|>#\[\]()<@:-])")


def escape(text: str) -> str:
    """Write a name or a title as it is, without formatting or mentions."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


_SETTINGS = {
    "name": "name",
    "topic": "topic",
    "nsfw": "age restriction",
    "slowmode": "slowmode",
    "thread_slowmode": "slowmode of the posts and threads",
    "archive_after": "time until threads are hidden",
    "bitrate": "sound quality",
    "user_limit": "user limit",
    "video_quality": "video quality",
    "require_tag": "requiring a tag",
    "sort_order": "order of the posts",
    "layout": "layout",
    "colors": "color",
    "kind": "type",
    "region": "region",
    "tags": "tags",
    "reaction": "default reaction",
    "icon": "icon",
    "hoist": "being shown separately",
    "mentionable": "being mentionable by anyone",
    "description": "description",
    "verification": "verification level",
    "notifications": "default notifications",
    "media_filter": "filter of sensitive media",
    "afk_channel": "inactive channel",
    "afk_timeout": "time until being inactive",
    "system_channel": "channel for the messages of Discord",
    "welcome": "messages when someone joins",
    "welcome_replies": "stickers to answer who joins",
    "boosts": "messages about boosts",
    "tips": "tips to set the server up",
    "progress_bar": "progress bar of the boosts",
    "rules_channel": "rules channel",
    "updates_channel": "updates channel for moderators",
    "safety_channel": "safety alerts channel",
    "locale": "main language",
    "enabled": "being on",
    "words": "words",
    "patterns": "patterns",
    "presets": "lists of words of Discord",
    "allowed": "allowed words",
    "mention_limit": "limit of mentions",
    "raids": "stopping raids of mentions",
    "block": "blocking it",
    "message": "message for who is blocked",
    "alert": "channel for the alerts",
    "timeout": "time out",
    "exempt_roles": "roles without the rule",
    "exempt_channels": "channels without the rule",
    "advanced": "counting the channels of the questions",
    "channels": "default channels",
    "questions": "questions",
}
_ONLY_ONE = {"server": "**The server**", "onboarding": "**The onboarding**"}
_VALUES: dict[str, dict[Any, str]] = {
    "video_quality": {1: "automatic", 2: "720p"},
    "sort_order": {None: "not set", 0: "latest activity", 1: "creation date"},
    "kind": {0: "text", 5: "announcements"},
    "region": {None: "automatic"},
    "icon": {"": "nothing", "image": "an image"},
    "layout": {0: "not set", 1: "list", 2: "gallery"},
    "verification": {0: "none", 1: "low", 2: "medium", 3: "high", 4: "highest"},
    "notifications": {0: "all the messages", 1: "only mentions"},
    "media_filter": {0: "off", 1: "members without roles", 2: "everyone"},
}


def _called(names: dict[str, Any], id: str | None) -> str:
    """How something was called, with the symbol of what it is."""
    name, kind = names.get(id or "", (f"ID {id}", None))
    if isinstance(kind, int) and kind != CATEGORY:
        return f"{'🔊' if kind in (VOICE, STAGE) else '#'}{escape(name)}"
    # Without the @ of a mention, even if it would not notify anyone.
    return f"**{escape(name.removeprefix('@'))}**"


_PRESETS = {1: "profanity", 2: "sexual content", 3: "slurs"}


def _several(items: Sequence[str]) -> str:
    """A few of them, and how many more there are."""
    text = ", ".join(items[:5])
    return f"{text} and {len(items) - 5} more" if len(items) > 5 else text or "nothing"


def _value(kind: str, path: str, value: Any, names: dict[str, Any]) -> str:
    if (kind, path) in REFERENCES:
        if value is None:
            return "none"
        found = value if isinstance(value, list) else [value]
        return _several([_called(names, id) for id in found])
    if path == "presets":
        return _several([_PRESETS.get(item, str(item)) for item in value])
    if path == "questions":
        return _several([escape(question["title"]) for question in value])
    if path in ("words", "patterns", "allowed"):
        # They can be offensive, and whoever reads it only needs to know how many there are.
        return f"{len(value)} in the list"
    if path in _VALUES:
        return _VALUES[path].get(value, str(value))
    if isinstance(value, bool):
        return "on" if value else "off"
    if path in ("slowmode", "thread_slowmode", "timeout", "afk_timeout"):
        return f"{value} s" if value else "off"
    if path == "archive_after":
        return f"{value // 60} h"
    if path == "bitrate":
        return f"{value // 1000} kbps"
    if path == "tags":
        value = ", ".join(tag["name"] for tag in value)
    if path == "reaction" and value.isdecimal():
        value = "a custom emoji"
    text = str(value)
    if len(text) > 80:
        text = text[:79] + "…"
    return escape(text) if text else "nothing"


def _sentence(
    kind: str, target: int, path: str, before: Any, after: Any, names: dict[str, Any]
) -> str:
    """A change, written with what it was called then. Both values are as they are saved."""
    called = _ONLY_ONE.get(kind) or _called(names, to_key(target))
    if path == "create":
        parent = after.get("parent")
        where = f" in {_called(names, parent)}" if parent else ""
        return f"✨ {called}: created{where}"
    if path == "delete":
        return f"🗑️ {called}: deleted"
    if path == PLACE:
        if after["after"] is None:
            where = "to the top"
        else:
            where = f"after {_called(names, after['after'])}"
        if after["parent"] != before["parent"]:
            if after["parent"] is None:
                return f"{called}: out of its category, {where}"
            return f"{called}: to {_called(names, after['parent'])}, {where}"
        return f"{called}: {where}"
    if path.startswith(("permissions.", "overwrites.")):
        permission = path.rpartition(".")[2].replace("_", " ").capitalize()
        if kind == "role":
            return f"{called}: {permission} {'✅' if after else '❌'}"
        who = _called(names, path.split(".")[1])
        mark = {"allow": "✅", "deny": "❌", "inherit": "as the server"}[after]
        return f"{called}: {permission} for {who} {mark}"
    old, new = (_value(kind, path, value, names) for value in (before, after))
    return f"{called}: {_SETTINGS.get(path, path)}, ~~{old}~~ → **{new}**"


def sentence(operation: Operation, names: dict[str, Any]) -> str:
    if isinstance(operation, CreateOperation):
        # Nobody has seen it yet, so it may not have a name anywhere else.
        kind = operation.kind if operation.type == "channel" else operation.type
        names = {**names, str(to_key(operation.target)): [operation.name, kind]}
    return _sentence(
        operation.type,
        operation.target,
        operation.path,
        to_json(operation.before),
        to_json(operation.after),
        names,
    )


def _when(value: datetime) -> str:
    return f"<t:{int(value.timestamp())}:R>"


def _planned(item: ProposalInfo) -> list[str]:
    """When it is going to be applied, if it is waiting for it."""
    if item.scheduled_at is None:
        return []
    moment = int(item.scheduled_at.timestamp())
    who = escape(item.scheduled_by)
    return [f"🕒 It is applied <t:{moment}:F> (<t:{moment}:R>), by {who}"]


def _card(text: str, color: int, url: str | None = None) -> Parts:
    parts: list[Any] = [rcrd.TextDisplay(text[:3900])]
    if url is not None:
        style = rcrd.ButtonStyle.LINK
        button = rcrd.Button(url=url, label="Open in the dashboard", style=style)
        parts.append(rcrd.ActionRow([button]))
    return [rcrd.Container(parts, accent_color=color)]


def error(code: str) -> Parts:
    return _card(f"❌ {ERRORS.get(code, ERRORS['failed'])}", ERROR_COLOR)


def title(proposal: ProposalInfo) -> str:
    """The title, or what it does if nobody wrote one."""
    if proposal.title:
        return escape(proposal.title)
    if proposal.undoes_id is not None:
        return "Undo another proposal"
    try:
        [first, *others] = proposal.read()
    except (PikitError, ValueError):
        return "No title"
    if first.type in _ONLY_ONE:
        text = f"Change {_ONLY_ONE[first.type].strip('*').lower()}"
    elif isinstance(first, SetOperation) and first.path == "name":
        text = f"Rename {escape(first.before)} to {escape(first.after)}"
    elif isinstance(first, CreateOperation):
        text = f"Create {escape(first.name)}"
    else:
        verb = "Delete" if isinstance(first, DeleteOperation) else "Change"
        text = f"{verb} {_called(proposal.names, to_key(first.target))}"
    return f"{text}, and {len(others)} more" if others else text


def proposals(found: Sequence[ProposalInfo], url: str | None) -> Parts:
    if not found:
        return _card("### Proposals\nThere is nothing open right now.", COLOR, url)
    lines = [
        f"{STATUS[item.status][0]} **#{item.number}** {title(item)}\n"
        f"-# {STATUS[item.status][1]} · {escape(item.author_name)} · {_when(item.updated_at)}"
        for item in found[:MAX_SHOWN]
    ]
    if len(found) > MAX_SHOWN:
        lines.append(f"-# And {len(found) - MAX_SHOWN} more")
    return _card("### Open proposals\n" + "\n".join(lines), COLOR, url)


def proposal(item: ProposalInfo, url: str | None) -> Parts:
    emoji, status, color = STATUS[item.status]
    try:
        changes = item.read()
    except PikitError:
        changes = []
    lines = [f"- {sentence(change, item.names)}" for change in changes[:MAX_SHOWN]]
    if len(changes) > MAX_SHOWN:
        lines.append(f"-# And {len(changes) - MAX_SHOWN} more")
    text = "\n".join([*_planned(item), *lines]) or "It does not change anything yet."
    return _card(
        f"### {title(item)} · #{item.number}\n{emoji} {status} · "
        f"{escape(item.author_name)} · {_when(item.updated_at)}\n{text}",
        color,
        url,
    )


def notice(
    item: ProposalInfo,
    approvals: int,
    needed: int,
    dashboard: str | None,
    *,
    asked: bool = False,
) -> Parts:
    """The message of a proposal in the channel of the server, with what can be done with it."""
    emoji, status, color = STATUS[item.status]
    url = dashboard and f"{dashboard}/servers/{item.guild_id}/pikit/{item.number}"
    lines = [
        f"### {title(item)} · #{item.number}",
        f"{emoji} {status} · {escape(item.author_name)}",
        *_planned(item),
    ]
    try:
        changes = item.read()
    except PikitError:
        changes = []
    lines += [f"- {sentence(change, item.names)}" for change in changes[:MAX_SHOWN]]
    if len(changes) > MAX_SHOWN:
        lines.append(f"-# And {len(changes) - MAX_SHOWN} more")
    is_open = item.status is Status.REVIEW
    problem = (item.plan or {}).get("problem")
    if is_open and problem:
        lines.append(f"⚠️ {ERRORS.get(problem, ERRORS['failed'])}")
    if is_open and asked:
        lines.append("🔁 Someone asked for changes")
    if is_open and (needed or approvals):
        lines.append(f"✅ {approvals} of {max(needed, approvals)} approvals")
    buttons = []
    if is_open:
        where = f"{item.id}:{item.edit}"
        style = rcrd.ButtonStyle
        buttons = [
            rcrd.Button(
                custom_id=f"pk:approve:{where}", label="Approve", style=style.SUCCESS
            ),
            rcrd.Button(
                custom_id=f"pk:changes:{where}",
                label="Ask for changes",
                style=style.SECONDARY,
            ),
            rcrd.Button(
                custom_id=f"pk:apply:{where}", label="Apply", style=style.PRIMARY
            ),
        ]
    if url:
        link = rcrd.ButtonStyle.LINK
        buttons.append(rcrd.Button(url=url, label="Open", style=link))
    parts: list[Any] = [rcrd.TextDisplay("\n".join(lines)[:3900])]
    if buttons:
        parts.append(rcrd.ActionRow(buttons))
    return [rcrd.Container(parts, accent_color=color)]


def done(text: str) -> Parts:
    return _card(f"✅ {text}", 0x2DC770)


def history(found: Sequence[HistoryInfo], url: str | None) -> Parts:
    lines = [
        f"- {_sentence(item.type, item.target_id, item.path, item.before, item.after, item.names)}\n"
        f"-# {escape(item.actor_name) or 'Unknown'} · {_when(item.created_at)}"
        + (f" · #{item.number}" if item.number else "")
        + ("" if item.is_ours else " · in Discord")
        for item in found
    ]
    return _card(
        "### History\n" + ("\n".join(lines) or "Nothing has been changed yet."),
        COLOR,
        url,
    )
