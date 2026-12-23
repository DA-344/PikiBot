"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .bundles.tools import TinkerBundle
    from .core.console import Tinker

_log = logging.getLogger(__name__)

_tinker: Tinker | None = None
_bundle: TinkerBundle | None = None


async def setup(bot: Bot) -> None:
    global _bundle, _tinker
    from .bundles.tools import TinkerBundle
    from .core.console import Tinker

    _tinker = Tinker(bot)
    bundle = TinkerBundle(_tinker)
    bot.add(bundle)
    _bundle = bundle
    _log.info("Loaded tinker extension")


async def teardown(bot: Bot) -> None:
    global _bundle, _tinker
    if _bundle is not None:
        bot.remove(_bundle)
        _bundle = None
    if _tinker is not None:
        _tinker.close()
        _tinker = None

    _log.info("Unloaded tinker extension")
