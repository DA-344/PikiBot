"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .bundles.management import AutomationBundle
    from .core.runtime import Automations

_log = logging.getLogger(__name__)

_automations: Automations | None = None
_bundle: AutomationBundle | None = None


async def setup(bot: Bot) -> None:
    global _automations, _bundle
    from .bundles.management import AutomationBundle
    from .core.runtime import Automations

    _automations = Automations(bot)
    bundle = AutomationBundle(_automations)
    bot.add(bundle)
    _bundle = bundle
    _log.info("Loaded automations extension")


async def teardown(bot: Bot) -> None:
    global _automations, _bundle
    if _bundle is not None:
        bot.remove(_bundle)
        _bundle = None
    if _automations is not None:
        await _automations.close()
        _automations = None

    _log.info("Unloaded automations extension")
