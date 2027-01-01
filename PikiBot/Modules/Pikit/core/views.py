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
from .i18n import N_, tr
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
    Status.DRAFT: ("📝", N_("Draft"), 0x747B8E),
    Status.REVIEW: ("👀", N_("Waiting for review"), 0x2DC770),
    Status.SCHEDULED: ("🕒", N_("Scheduled"), COLOR),
    Status.APPLYING: ("⏳", N_("Applying"), 0xF2A33A),
    Status.APPLIED: ("✅", N_("Applied"), 0x2DC770),
    Status.PARTIAL: ("⚠️", N_("Partly applied"), 0xF2A33A),
    Status.FAILED: ("❌", N_("Not applied"), ERROR_COLOR),
    Status.CANCELLED: ("🚫", N_("Closed"), 0x747B8E),
}
_MARKDOWN = re.compile(r"([\\*_~`|>#\[\]()<@:-])")


def escape(text: str) -> str:
    """Write a name or a title as it is, without formatting or mentions."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


_SETTINGS = {
    "name": N_("name"),
    "topic": N_("topic"),
    "nsfw": N_("age restriction"),
    "slowmode": N_("slowmode"),
    "thread_slowmode": N_("slowmode of the posts and threads"),
    "archive_after": N_("time until threads are hidden"),
    "bitrate": N_("sound quality"),
    "user_limit": N_("user limit"),
    "video_quality": N_("video quality"),
    "require_tag": N_("requiring a tag"),
    "sort_order": N_("order of the posts"),
    "layout": N_("layout"),
    "colors": N_("color"),
    "kind": N_("type"),
    "region": N_("region"),
    "tags": N_("tags"),
    "reaction": N_("default reaction"),
    "icon": N_("icon"),
    "hoist": N_("being shown separately"),
    "mentionable": N_("being mentionable by anyone"),
    "description": N_("description"),
    "verification": N_("verification level"),
    "notifications": N_("default notifications"),
    "media_filter": N_("filter of sensitive media"),
    "afk_channel": N_("inactive channel"),
    "afk_timeout": N_("time until being inactive"),
    "system_channel": N_("channel for the messages of Discord"),
    "welcome": N_("messages when someone joins"),
    "welcome_replies": N_("stickers to answer who joins"),
    "boosts": N_("messages about boosts"),
    "tips": N_("tips to set the server up"),
    "progress_bar": N_("progress bar of the boosts"),
    "rules_channel": N_("rules channel"),
    "updates_channel": N_("updates channel for moderators"),
    "safety_channel": N_("safety alerts channel"),
    "locale": N_("main language"),
    "enabled": N_("being on"),
    "words": N_("words"),
    "patterns": N_("patterns"),
    "presets": N_("lists of words of Discord"),
    "allowed": N_("allowed words"),
    "mention_limit": N_("limit of mentions"),
    "raids": N_("stopping raids of mentions"),
    "block": N_("blocking it"),
    "message": N_("message for who is blocked"),
    "alert": N_("channel for the alerts"),
    "timeout": N_("time out"),
    "exempt_roles": N_("roles without the rule"),
    "exempt_channels": N_("channels without the rule"),
    "advanced": N_("counting the channels of the questions"),
    "channels": N_("default channels"),
    "questions": N_("questions"),
}
_ONLY_ONE = {"server": N_("**The server**"), "onboarding": N_("**The onboarding**")}
_CHANGE_ONE = {
    "server": N_("Change the server"),
    "onboarding": N_("Change the onboarding"),
}
_VALUES: dict[str, dict[Any, str]] = {
    "video_quality": {1: N_("automatic"), 2: "720p"},
    "sort_order": {
        None: N_("not set"),
        0: N_("latest activity"),
        1: N_("creation date"),
    },
    "kind": {0: N_("text"), 5: N_("announcements")},
    "region": {None: N_("automatic")},
    "icon": {"": N_("nothing"), "image": N_("an image")},
    "layout": {0: N_("not set"), 1: N_("a list"), 2: N_("a gallery")},
    "verification": {
        0: N_("none"),
        1: N_("low"),
        2: N_("medium"),
        3: N_("high"),
        4: N_("highest"),
    },
    "notifications": {0: N_("all the messages"), 1: N_("only mentions")},
    "media_filter": {0: N_("off"), 1: N_("members without roles"), 2: N_("everyone")},
}


def _called(names: dict[str, Any], id: str | None) -> str:
    """How something was called, with the symbol of what it is."""
    name, kind = names.get(id or "", (f"ID {id}", None))
    if isinstance(kind, int) and kind != CATEGORY:
        return f"{'🔊' if kind in (VOICE, STAGE) else '#'}{escape(name)}"
    # Without the @ of a mention, even if it would not notify anyone.
    return f"**{escape(name.removeprefix('@'))}**"


_PRESETS = {1: N_("profanity"), 2: N_("sexual content"), 3: N_("slurs")}
# The names that Discord uses.
PERMISSIONS = {
    "view_channel": N_("View Channels"),
    "manage_channels": N_("Manage Channels"),
    "manage_roles": N_("Manage Roles"),
    "manage_webhooks": N_("Manage Webhooks"),
    "manage_guild": N_("Manage Server"),
    "view_audit_log": N_("View Audit Log"),
    "view_guild_insights": N_("View Server Insights"),
    "create_guild_expressions": N_("Create Expressions"),
    "manage_guild_expressions": N_("Manage Expressions"),
    "view_creator_monetization_analytics": N_("View Monetization Analytics"),
    "create_instant_invite": N_("Create Invite"),
    "change_nickname": N_("Change Nickname"),
    "manage_nicknames": N_("Manage Nicknames"),
    "kick_members": N_("Kick Members"),
    "ban_members": N_("Ban Members"),
    "moderate_members": N_("Time Out Members"),
    "send_messages": N_("Send Messages"),
    "send_messages_in_threads": N_("Send Messages in Threads"),
    "create_public_threads": N_("Create Public Threads"),
    "create_private_threads": N_("Create Private Threads"),
    "embed_links": N_("Embed Links"),
    "attach_files": N_("Attach Files"),
    "add_reactions": N_("Add Reactions"),
    "use_external_emojis": N_("Use External Emoji"),
    "use_external_stickers": N_("Use External Stickers"),
    "mention_everyone": N_("Mention Everyone"),
    "manage_messages": N_("Manage Messages"),
    "pin_messages": N_("Pin Messages"),
    "bypass_slowmode": N_("Bypass Slowmode"),
    "manage_threads": N_("Manage Threads"),
    "read_message_history": N_("Read Message History"),
    "send_tts_messages": N_("Send Text-to-Speech Messages"),
    "send_voice_messages": N_("Send Voice Messages"),
    "send_polls": N_("Create Polls"),
    "connect": N_("Connect"),
    "speak": N_("Speak"),
    "stream": N_("Video"),
    "use_soundboard": N_("Use Soundboard"),
    "use_external_sounds": N_("Use External Sounds"),
    "use_vad": N_("Use Voice Activity"),
    "priority_speaker": N_("Priority Speaker"),
    "mute_members": N_("Mute Members"),
    "deafen_members": N_("Deafen Members"),
    "move_members": N_("Move Members"),
    "set_voice_channel_status": N_("Set Voice Channel Status"),
    "request_to_speak": N_("Request to Speak"),
    "use_application_commands": N_("Use Commands"),
    "use_embedded_activities": N_("Use Activities"),
    "use_external_apps": N_("Use External Apps"),
    "create_events": N_("Create Events"),
    "manage_events": N_("Manage Events"),
    "administrator": N_("Administrator"),
}
_STATES = {"allow": "✅", "deny": "❌"}


def _several(items: Sequence[str]) -> str:
    """A few of them, and how many more there are."""
    text = ", ".join(items[:5])
    if len(items) > 5:
        return tr("{items} and {n} more", items=text, n=len(items) - 5)
    return text or tr("nothing")


def _value(kind: str, path: str, value: Any, names: dict[str, Any]) -> str:
    if (kind, path) in REFERENCES:
        if value is None:
            return tr("none")
        found = value if isinstance(value, list) else [value]
        return _several([_called(names, id) for id in found])
    if path == "presets":
        return _several([tr(_PRESETS.get(item, str(item))) for item in value])
    if path == "questions":
        return _several([escape(question["title"]) for question in value])
    if path in ("words", "patterns", "allowed"):
        # They can be offensive, and whoever reads it only needs to know how many there are.
        return tr("{n} in the list", n=len(value))
    if path in _VALUES:
        return tr(_VALUES[path].get(value, str(value)))
    if isinstance(value, bool):
        return tr("on") if value else tr("off")
    if path in ("slowmode", "thread_slowmode", "timeout", "afk_timeout"):
        return f"{value} s" if value else tr("off")
    if path == "archive_after":
        return f"{value // 60} h"
    if path == "bitrate":
        return f"{value // 1000} kbps"
    if path == "tags":
        value = ", ".join(tag["name"] for tag in value)
    if path == "reaction" and value.isdecimal():
        value = tr("a custom emoji")
    text = str(value)
    if len(text) > 80:
        text = text[:79] + "…"
    return escape(text) if text else tr("nothing")


def _sentence(
    kind: str, target: int, path: str, before: Any, after: Any, names: dict[str, Any]
) -> str:
    """A change, written with what it was called then. Both values are as they are saved."""
    only = _ONLY_ONE.get(kind)
    called = tr(only) if only else _called(names, to_key(target))
    if path == "create":
        if parent := after.get("parent"):
            inside = _called(names, parent)
            return tr("✨ {name}: created in {category}", name=called, category=inside)
        return tr("✨ {name}: created", name=called)
    if path == "delete":
        return tr("🗑️ {name}: deleted", name=called)
    if path == PLACE:
        return _moved(called, before, after, names)
    if path.startswith(("permissions.", "overwrites.")):
        name = path.rpartition(".")[2]
        permission = tr(PERMISSIONS[name]) if name in PERMISSIONS else name
        if kind == "role":
            return tr(
                "{name}: {permission} {state}",
                name=called,
                permission=permission,
                state="✅" if after else "❌",
            )
        return tr(
            "{name}: {permission} for {who} {state}",
            name=called,
            permission=permission,
            who=_called(names, path.split(".")[1]),
            state=_STATES.get(after) or tr("as the server"),
        )
    old, new = (_value(kind, path, value, names) for value in (before, after))
    setting = tr(_SETTINGS[path]) if path in _SETTINGS else path
    return tr(
        "{name}: {setting}, ~~{before}~~ → **{after}**",
        name=called,
        setting=setting,
        before=old,
        after=new,
    )


def _moved(called: str, before: Any, after: Any, names: dict[str, Any]) -> str:
    """Where something is now. Each one is a whole sentence, as languages order them differently."""
    values = {"name": called}
    if after["after"] is not None:
        values["other"] = _called(names, after["after"])
    if after["parent"] == before["parent"]:
        text = N_("{name}: after {other}"), N_("{name}: to the top")
    elif after["parent"] is None:
        text = (
            N_("{name}: out of its category, after {other}"),
            N_("{name}: out of its category, to the top"),
        )
    else:
        values["category"] = _called(names, after["parent"])
        text = (
            N_("{name}: to {category}, after {other}"),
            N_("{name}: to {category}, to the top"),
        )
    after_other, at_the_top = text
    chosen = at_the_top if after["after"] is None else after_other
    return tr(chosen, **values)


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
    return [
        tr(
            "🕒 It is applied {date} ({when}), by {who}",
            date=f"<t:{moment}:F>",
            when=f"<t:{moment}:R>",
            who=escape(item.scheduled_by),
        )
    ]


def _card(text: str, color: int, url: str | None = None) -> Parts:
    parts: list[Any] = [rcrd.TextDisplay(text[:3900])]
    if url is not None:
        style = rcrd.ButtonStyle.LINK
        button = rcrd.Button(url=url, label=tr("Open in the dashboard"), style=style)
        parts.append(rcrd.ActionRow([button]))
    return [rcrd.Container(parts, accent_color=color)]


def _explain(code: str) -> str:
    return tr(ERRORS.get(code, ERRORS["failed"]))


def error(code: str) -> Parts:
    return _card(f"❌ {_explain(code)}", ERROR_COLOR)


def _more(amount: int) -> str:
    return "-# " + tr("And {n} more", n=amount)


def title(proposal: ProposalInfo) -> str:
    """The title, or what it does if nobody wrote one."""
    if proposal.title:
        return escape(proposal.title)
    if proposal.undoes_id is not None:
        return tr("Undo another proposal")
    try:
        [first, *others] = proposal.read()
    except (PikitError, ValueError):
        return tr("No title")
    if first.type in _CHANGE_ONE:
        text = tr(_CHANGE_ONE[first.type])
    elif isinstance(first, SetOperation) and first.path == "name":
        text = tr(
            "Rename {before} to {after}",
            before=escape(first.before),
            after=escape(first.after),
        )
    elif isinstance(first, CreateOperation):
        text = tr("Create {name}", name=escape(first.name))
    else:
        name = _called(proposal.names, to_key(first.target))
        if isinstance(first, DeleteOperation):
            text = tr("Delete {name}", name=name)
        else:
            text = tr("Change {name}", name=name)
    return tr("{title}, and {n} more", title=text, n=len(others)) if others else text


def proposals(found: Sequence[ProposalInfo], url: str | None) -> Parts:
    if not found:
        return _card(tr("### Proposals\nThere is nothing open right now."), COLOR, url)
    lines = [
        f"{STATUS[item.status][0]} **#{item.number}** {title(item)}\n"
        f"-# {tr(STATUS[item.status][1])} · {escape(item.author_name)} · {_when(item.updated_at)}"
        for item in found[:MAX_SHOWN]
    ]
    if len(found) > MAX_SHOWN:
        lines.append(_more(len(found) - MAX_SHOWN))
    return _card(tr("### Open proposals") + "\n" + "\n".join(lines), COLOR, url)


def proposal(item: ProposalInfo, url: str | None) -> Parts:
    emoji, status, color = STATUS[item.status]
    try:
        changes = item.read()
    except PikitError:
        changes = []
    lines = [f"- {sentence(change, item.names)}" for change in changes[:MAX_SHOWN]]
    if len(changes) > MAX_SHOWN:
        lines.append(_more(len(changes) - MAX_SHOWN))
    text = "\n".join([*_planned(item), *lines]) or tr(
        "It does not change anything yet."
    )
    return _card(
        f"### {title(item)} · #{item.number}\n{emoji} {tr(status)} · "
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
        f"{emoji} {tr(status)} · {escape(item.author_name)}",
        *_planned(item),
    ]
    try:
        changes = item.read()
    except PikitError:
        changes = []
    lines += [f"- {sentence(change, item.names)}" for change in changes[:MAX_SHOWN]]
    if len(changes) > MAX_SHOWN:
        lines.append(_more(len(changes) - MAX_SHOWN))
    is_open = item.status is Status.REVIEW
    problem = (item.plan or {}).get("problem")
    if is_open and problem:
        lines.append(f"⚠️ {_explain(problem)}")
    if is_open and asked:
        lines.append(tr("🔁 Someone asked for changes"))
    if is_open and (needed or approvals):
        lines.append(
            tr(
                "✅ {n} of {total} approvals",
                n=approvals,
                total=max(needed, approvals),
            )
        )
    buttons = []
    if is_open:
        where = f"{item.id}:{item.edit}"
        style = rcrd.ButtonStyle
        buttons = [
            rcrd.Button(
                custom_id=f"pk:approve:{where}",
                label=tr("Approve"),
                style=style.SUCCESS,
            ),
            rcrd.Button(
                custom_id=f"pk:changes:{where}",
                label=tr("Ask for changes"),
                style=style.SECONDARY,
            ),
            rcrd.Button(
                custom_id=f"pk:apply:{where}", label=tr("Apply"), style=style.PRIMARY
            ),
        ]
    if url:
        link = rcrd.ButtonStyle.LINK
        buttons.append(rcrd.Button(url=url, label=tr("Open"), style=link))
    parts: list[Any] = [rcrd.TextDisplay("\n".join(lines)[:3900])]
    if buttons:
        parts.append(rcrd.ActionRow(buttons))
    return [rcrd.Container(parts, accent_color=color)]


def done(text: str) -> Parts:
    return _card(f"✅ {text}", 0x2DC770)


def history(found: Sequence[HistoryInfo], url: str | None) -> Parts:
    lines = [
        f"- {_sentence(item.type, item.target_id, item.path, item.before, item.after, item.names)}\n"
        f"-# {escape(item.actor_name) or tr('Unknown')} · {_when(item.created_at)}"
        + (f" · #{item.number}" if item.number else "")
        + ("" if item.is_ours else " · " + tr("in Discord"))
        for item in found
    ]
    return _card(
        tr("### History")
        + "\n"
        + ("\n".join(lines) or tr("Nothing has been changed yet.")),
        COLOR,
        url,
    )
