"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .bundles.sync import DashboardBundle
    from .core.modules import ModuleStore
    from .core.sync import GuildSync

_log = logging.getLogger(__name__)

_sync: GuildSync | None = None
_modules: ModuleStore | None = None
_bundle: DashboardBundle | None = None


async def setup(bot: Bot) -> None:
    global _bundle, _modules, _sync
    from .bundles.sync import DashboardBundle
    from .core.modules import ModuleStore
    from .core.sync import GuildSync

    _sync = GuildSync(bot)
    _modules = ModuleStore(bot)
    bot.switches.attach(_modules)
    bot.prefixes.attach(_modules)
    bot.languages.attach(_modules)
    bundle = DashboardBundle(_sync, _modules)
    bot.add(bundle)
    _bundle = bundle
    _log.info("Loaded dashboard extension")


async def teardown(bot: Bot) -> None:
    global _bundle, _modules, _sync
    if _bundle is not None:
        bot.remove(_bundle)
        _bundle = None
    if _sync is not None:
        await _sync.close()
        _sync = None
    if _modules is not None:
        bot.switches.attach(None)
        bot.prefixes.attach(None)
        bot.languages.attach(None)
        await _modules.close()
        _modules = None

    _log.info("Unloaded dashboard extension")
