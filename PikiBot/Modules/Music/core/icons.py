"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The emojis of the player. They are the ones in the assets folder, which are uploaded to the
# application of the bot, or normal ones if there are none.
from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "emojis"
PREFIX = "music_"
DEFAULTS = {
    "play": "▶️",
    "pause": "⏸️",
    "next": "⏭️",
    "previous": "⏮️",
    "shuffle": "🔀",
    "loop": "🔁",
    "loop_one": "🔂",
    "quieter": "🔉",
    "louder": "🔊",
    "add": "➕",
    "queue": "📜",
    "stop": "⏹️",
    "autoplay": "♾️",
    "clear": "🗑️",
    "settings": "⚙️",
    "yes": "✅",
    "no": "❌",
    "page_back": "◀️",
    "page_next": "▶️",
}
# The parts of the progress bar. They are only used if there are all of them.
BAR = (
    "bar_start_empty",
    "bar_start",
    "bar_middle_empty",
    "bar_middle_half",
    "bar_middle",
    "bar_end_empty",
    "bar_end",
)
BAR_SIZE = 12
_TEXT_SIZE = 16
_custom: dict[str, str] = {}


def icon(name: str) -> str:
    """Get an emoji of the player."""
    return _custom.get(name) or DEFAULTS[name]


def progress(done: float) -> str:
    """Draw a progress bar, from 0 to 1."""
    done = min(max(done, 0), 1)
    if not all(name in _custom for name in BAR):
        index = min(int(done * _TEXT_SIZE), _TEXT_SIZE - 1)
        return "▬" * index + "🔘" + "▬" * (_TEXT_SIZE - 1 - index)
    last = BAR_SIZE - 1
    index = round(done * last)
    parts = ["bar_start"]
    for part in range(1, last):
        kind = "" if part < index else "_half" if part == index else "_empty"
        parts.append(f"bar_middle{kind}")
    parts.append("bar_end" if index == last else "bar_end_empty")
    return "".join(_custom[name] for name in parts)


async def load(bot: Bot) -> None:
    """Find the emojis of the application, and upload the ones that are missing."""
    names = {*DEFAULTS, *BAR}
    files = {path.stem: path for path in ASSETS.glob("*.png") if path.stem in names}
    if not files:
        return
    try:
        found = {emoji.name: emoji for emoji in await bot.http.fetch_application_emojis()}
        for name, path in files.items():
            emoji = found.get(PREFIX + name)
            if emoji is None:
                image = base64.b64encode(path.read_bytes()).decode()
                emoji = await bot.http.create_application_emoji(
                    PREFIX + name, f"data:image/png;base64,{image}"
                )
            _custom[name] = f"<:{emoji.name}:{emoji.id}>"
    except Exception:  # music has to work without them
        _log.exception("Not every emoji of the music player is available")
