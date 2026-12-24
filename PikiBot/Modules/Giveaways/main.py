"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot, PikiBundle

    from .core.runtime import Giveaways

_log = logging.getLogger(__name__)

_giveaways: Giveaways | None = None
_bundles: list[PikiBundle] = []


async def setup(bot: Bot) -> None:
    global _giveaways
    from .bundles.members import MemberBundle
    from .bundles.panel import PanelBundle
    from .core.runtime import Giveaways

    _giveaways = Giveaways(bot)
    for bundle in (PanelBundle(bot, _giveaways), MemberBundle(_giveaways)):
        bot.add(bundle)
        _bundles.append(bundle)
    _giveaways.start()
    _log.info("Loaded giveaways extension")


async def teardown(bot: Bot) -> None:
    global _giveaways
    while _bundles:
        bot.remove(_bundles.pop())
    if _giveaways is not None:
        await _giveaways.stop()
        _giveaways = None

    _log.info("Unloaded giveaways extension")
