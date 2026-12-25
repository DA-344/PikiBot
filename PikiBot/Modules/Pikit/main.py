"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot, PikiBundle

    from .core.runtime import Pikit

_log = logging.getLogger(__name__)

_pikit: Pikit | None = None
_bundles: list[PikiBundle] = []


async def setup(bot: Bot) -> None:
    global _pikit
    from .bundles.proposals import ProposalBundle
    from .core.runtime import Pikit

    _pikit = Pikit(bot)
    bundle = ProposalBundle(bot, _pikit)
    bot.add(bundle)
    _bundles.append(bundle)
    _pikit.start()
    _log.info("Loaded Pikit extension")


async def teardown(bot: Bot) -> None:
    global _pikit
    while _bundles:
        bot.remove(_bundles.pop())
    if _pikit is not None:
        await _pikit.stop()
        _pikit = None

    _log.info("Unloaded Pikit extension")
