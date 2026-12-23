"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from PikiBot.API import ExtensionInfo

if TYPE_CHECKING:
    from PikiBot.API import Bot

__all__ = ("Change", "Found", "discover", "find")


@dataclass(frozen=True, slots=True)
class Found:
    """An extension that exists in the folders of the bot, whether it is loaded or not."""

    key: str
    """The parent and the name of the folder, such as ``Modules.Economy``."""
    path: Path
    info: ExtensionInfo | None
    """The metadata, or ``None`` if it is not valid."""
    loaded: bool

    @property
    def name(self) -> str:
        return self.path.name if self.info is None else self.info.name

    @property
    def missing(self) -> list[str]:
        """The dependencies that are not installed."""
        if self.info is None:
            return []
        return [
            f"{name}{dependency.specifier}"
            for name, dependency in self.info.dependencies.items()
            if not dependency.is_satisfied()
        ]


@dataclass(frozen=True, slots=True)
class Change:
    """An extension that is being loaded, reloaded or unloaded."""

    key: str
    name: str
    state: str
    """What is happening, such as ``Reloading``."""
    message_id: int | None
    """The panel that shows the result when it ends, which cannot be used until then."""

    def __str__(self) -> str:
        return f"**{self.name}** is {self.state.lower()}. Wait until it ends."


def discover(bot: Bot) -> list[Found]:
    """Find every extension in the folders of modules and plugins."""
    loaded = {extension.info.name for extension in bot.extensions}
    result: list[Found] = []
    for root in (bot.DEFAULT_MODULES_PATH, bot.DEFAULT_PLUGINS_PATH):
        for file in sorted(root.glob("*/extension.yml")):
            try:
                data = yaml.safe_load(file.read_text("utf-8"))
                info = ExtensionInfo.from_dict(data)
            except Exception:
                info = None
            result.append(
                Found(
                    key=f"{root.name}.{file.parent.name}",
                    path=file.parent,
                    info=info,
                    loaded=info is not None and info.name in loaded,
                )
            )
    return result


def find(bot: Bot, name: str) -> Found | None:
    """Find an extension by its name, its folder or its key."""
    wanted = name.casefold()
    for item in discover(bot):
        if wanted in (
            item.key.casefold(),
            item.name.casefold(),
            item.path.name.casefold(),
        ):
            return item
    return None
