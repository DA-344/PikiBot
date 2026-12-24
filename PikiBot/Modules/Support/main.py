"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot, PikiBundle

    from .core.runtime import SupportDesk

_log = logging.getLogger(__name__)

_desk: SupportDesk | None = None
_bundles: list[PikiBundle] = []


async def setup(bot: Bot) -> None:
    global _desk
    from .bundles.events import EventBundle
    from .bundles.tickets import TicketBundle
    from .core.automations import register
    from .core.runtime import SupportDesk

    _desk = SupportDesk(bot)
    _desk.events = register(bot, _desk)
    for bundle in (TicketBundle(_desk), EventBundle(_desk)):
        bot.add(bundle)
        _bundles.append(bundle)
    _desk.start()
    _log.info("Loaded support desk extension")


async def teardown(bot: Bot) -> None:
    global _desk
    while _bundles:
        bot.remove(_bundles.pop())
    if _desk is not None:
        await _desk.stop()
        _desk = None

    _log.info("Unloaded support desk extension")
