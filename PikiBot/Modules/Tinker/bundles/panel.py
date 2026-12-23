"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

The pages of the panel, which is opened with ``tinker``.
"""

from __future__ import annotations

import platform
from inspect import isawaitable
from typing import TYPE_CHECKING, Any

import rcrd

from PikiBot.API import Database

from ..core.console import GRAY, GREEN, RED, YELLOW, button, card
from ..core.extensions import discover

if TYPE_CHECKING:
    from ..core.console import Tinker

__all__ = ("extension_page", "form", "render")

PRIMARY, DANGER = rcrd.ButtonStyle.PRIMARY, rcrd.ButtonStyle.DANGER


def _tabs(current: str, *, locked: bool = False) -> rcrd.ActionRow:
    tabs = (
        ("home", "Home", "🏠"),
        ("extensions", "Extensions", "🧩"),
        ("jobs", "Running", "⏳"),
    )
    return rcrd.ActionRow(
        [
            button(f"go:{page}", label, emoji, disabled=locked or page == current)
            for page, label, emoji in tabs
        ]
    )


async def _home(tinker: Tinker) -> list[Any]:
    bot = tinker.bot
    guilds = bot.cache.guild_ids()
    guilds = await guilds if isawaitable(guilds) else guilds
    content = bool(bot.intents & rcrd.Intents.MESSAGE_CONTENT)
    facts = {
        "Loaded": f"<t:{tinker.started}:R>",
        "Servers": len(guilds),
        "Commands": sum(1 for _ in bot.commands.walk()),
        "Extensions": f"{len(bot.extensions)} of {len(discover(bot))} loaded",
        "Database": "connected" if Database.is_initialized() else "not connected",
        "Message content": "enabled" if content else "⚠️ disabled",
        "Variables": "kept between runs" if tinker.repl.retain else "not kept",
    }
    versions = (
        f"Python {platform.python_version()} · rcrd {rcrd.__version__}"
        f" · {platform.system()} {platform.release()}"
    )
    text = "\n".join(f"**{name}** {value}" for name, value in facts.items())
    return [
        card("🔧 Tinker", text, footer=versions),
        rcrd.ActionRow(
            [
                button("new:python", "Run Python", "🐍", style=PRIMARY),
                button("new:shell", "Run in shell", "💻"),
                button("new:sql", "Run SQL", "🗃️", disabled=not Database.__engine__),
                button("sync", "Sync commands", "🔄"),
                button("ping", "Ping", "📶"),
            ]
        ),
        _tabs("home"),
    ]


def _icon(tinker: Tinker, item: Any) -> str:
    if tinker.change is not None and tinker.change.key == item.key:
        return "🟡"
    if item.loaded:
        return "🟢"
    return "🔴" if item.info is None else "⚪"


def _extensions(tinker: Tinker) -> list[Any]:
    found = discover(tinker.bot)
    lines = [
        f"{_icon(tinker, item)} **{item.name}**"
        + ("" if item.info is None else f" `{item.info.version}`")
        + f"\n-# {item.key.partition('.')[0]}"
        + (f" · needs {', '.join(item.missing)}" if item.missing else "")
        for item in found
    ]
    result: list[Any] = [
        card(
            "🧩 Extensions",
            "\n".join(lines) or "There are no extensions.",
            footer="🟢 loaded · 🟡 changing · ⚪ not loaded · 🔴 extension.yml is not valid",
        )
    ]
    # Discord accepts 25 options. The rest can still be used with the commands.
    options = [
        rcrd.SelectOption(item.name[:100], item.key[:100], emoji=_icon(tinker, item))
        for item in found[:25]
    ]
    if options:
        select = rcrd.StringSelect(
            "tinker:choose", options, placeholder="Choose an extension"
        )
        result.append(rcrd.ActionRow([select]))
    return [*result, _tabs("extensions")]


def extension_page(
    tinker: Tinker, key: str, notice: str | None = None, *, locked: bool = False
) -> list[Any]:
    """Show an extension with the buttons to load, reload and unload it.

    ``locked`` disables every button, because the page is replaced when the extension changes.
    """
    item = next((item for item in discover(tinker.bot) if item.key == key), None)
    if item is None:
        return _extensions(tinker)
    if item.info is None:
        facts = ["The `extension.yml` file is not valid."]
    else:
        facts = [
            item.info.description or "",
            f"**Version** {item.info.version}",
            f"**Author** {item.info.author.name}",
            f"**Folder** `{item.path.name}`",
        ]
        if item.missing:
            facts.append(f"**Missing** {', '.join(item.missing)}")
    icon = _icon(tinker, item)
    change = tinker.change if icon == "🟡" else None
    if change is not None:
        status, color = f"{change.state}…", YELLOW
    else:
        status, color = {
            "🟢": ("Loaded", GREEN),
            "⚪": ("Not loaded", GRAY),
            "🔴": ("Not valid", RED),
        }[icon]
    busy = locked or change is not None
    texts = [notice] if notice else []
    row = [
        button(f"ext:reload:{key}", "Reload", "🔄", style=PRIMARY, disabled=busy)
        if item.loaded
        else button(
            f"ext:load:{key}",
            "Load",
            "📥",
            style=PRIMARY,
            disabled=busy or item.info is None or bool(item.missing),
        ),
        button(
            f"ext:unload:{key}",
            "Unload",
            "📤",
            style=DANGER,
            # Without this extension, only a restart could bring it back.
            disabled=busy or not item.loaded or item.name == "Tinker",
        ),
    ]
    return [
        card(
            f"🧩 {item.name}",
            *texts,
            "\n".join(filter(None, facts)),
            color=color,
            footer=f"{icon} {status}",
        ),
        rcrd.ActionRow(row),
        _tabs("extension", locked=locked),
    ]


def _jobs(tinker: Tinker) -> list[Any]:
    jobs = list(tinker.jobs.values())
    if not jobs:
        return [card("⏳ Running", "Nothing is running.", color=GRAY), _tabs("none")]
    parts: list[Any] = [rcrd.TextDisplay("### ⏳ Running")]
    # Every job uses three components, and a message can have 40.
    for job in jobs[:8]:
        detail = " ".join(job.detail.replace("`", "'").split())[:80]
        text = f"**{job.id}** · {job.title} · <t:{int(job.started)}:R>"
        stop = button(f"stop:{job.id}", "Stop", "⏹️", style=DANGER)
        text += f"\n`{detail}`" if detail else ""
        parts.append(rcrd.Section([rcrd.TextDisplay(text)], stop))
    if len(jobs) > 8:
        parts.append(rcrd.TextDisplay(f"-# And {len(jobs) - 8} more"))
    return [rcrd.Container(parts, accent_color=GREEN), _tabs("none")]


async def render(tinker: Tinker, page: str) -> list[Any]:
    """Build a page of the panel."""
    if page == "extensions":
        return _extensions(tinker)
    if page == "jobs":
        return _jobs(tinker)
    return await _home(tinker)


def form(kind: str) -> tuple[str, list[Any]]:
    """The title and the fields of the form that runs something."""
    title, label, description, placeholder = {
        "python": (
            "Run Python",
            "Code",
            "bot, ctx, guild, channel, author, db and rcrd are available.",
            "await bot.http.fetch_me()",
        ),
        "shell": ("Run in shell", "Command", None, "git status"),
        "sql": (
            "Run SQL",
            "Query",
            "Changes are saved right away.",
            "SELECT * FROM ...",
        ),
    }[kind]
    text = rcrd.TextInput(
        "code",
        style=rcrd.TextInputStyle.PARAGRAPH,
        max_length=4000,
        placeholder=placeholder,
    )
    return title, [rcrd.Label(label, text, description=description)]
