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

    from .bundles.base import EcoBundle
    from .bundles.business import BusinessBundle
    from .core.runtime import Economy

_log = logging.getLogger(__name__)

SETTINGS = EconomySettings()

_economy: Economy | None = None
_business: BusinessBundle | None = None
_bundles: list[EcoBundle] = []


async def setup(bot: Bot) -> None:
    global _business, _economy
    from .bundles.bank import BankBundle
    from .bundles.business import BusinessBundle
    from .bundles.citizen import CitizenBundle
    from .bundles.government import GovernmentBundle
    from .bundles.market import MarketBundle
    from .bundles.menu import MenuBundle
    from .core.runtime import Economy

    _economy = Economy(bot, SETTINGS)
    _business = BusinessBundle(bot, _economy)
    for bundle in (
        CitizenBundle(bot, _economy),
        GovernmentBundle(bot, _economy),
        _business,
        MarketBundle(bot, _economy),
        BankBundle(bot, _economy),
        MenuBundle(bot, _economy, _business),
    ):
        bot.add(bundle)
        _bundles.append(bundle)
    _business.start()
    _economy.start()
    _log.info("Loaded economy extension")


async def teardown(bot: Bot) -> None:
    global _business, _economy
    while _bundles:
        bot.remove(_bundles.pop())
    if _business is not None:
        await _business.stop()
        _business = None
    if _economy is not None:
        await _economy.stop()
        _economy = None

    _log.info("Unloaded economy extension")
