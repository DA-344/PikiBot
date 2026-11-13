"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .core.settings import EconomySettings

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .core.runtime import Economy

_log = logging.getLogger(__name__)

SETTINGS = EconomySettings()

_economy: Economy | None = None
_COG_NAMES = ("Economy", "Government", "Business", "Market", "InterserverBank")


async def setup(bot: Bot) -> None:
    global _economy
    from .cogs.bank import BankCog
    from .cogs.business import BusinessCog
    from .cogs.citizen import CitizenCog
    from .cogs.government import GovernmentCog
    from .cogs.market import MarketCog
    from .core.runtime import Economy

    _economy = Economy(bot, SETTINGS)
    for cog in (CitizenCog, GovernmentCog, BusinessCog, MarketCog, BankCog):
        await bot.add_cog(cog(bot, _economy))
    _economy.start()
    _log.info("Loaded economy extension")


async def teardown(bot: Bot) -> None:
    global _economy
    for name in _COG_NAMES:
        await bot.remove_cog(name)
    if _economy is not None:
        await _economy.stop()
        _economy = None

    _log.info("Unloaded economy extension")
