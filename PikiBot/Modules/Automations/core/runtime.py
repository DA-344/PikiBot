"""Run server automations using rcrd events and the shared database."""

from __future__ import annotations

import logging
from collections import OrderedDict, deque
from time import monotonic
from typing import TYPE_CHECKING, Any

import rcrd
from async_lru import alru_cache

from PikiBot.API import Database, DatabaseEvent

from ..skrix.runtime import Event, Rule, Send, SkrixError, compile_rule, run_rule
from . import store

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_SEND_WINDOW = 10
_SEND_LIMIT = 5


class Automations:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._closed = False
        self._rules = alru_cache(maxsize=256, ttl=30)(self._load_rules)
        self._send_times: OrderedDict[int, deque[float]] = OrderedDict()
        self._unsubscribe = Database.events.subscribe("automations", self._on_change)

    def _on_change(self, event: DatabaseEvent) -> None:
        if event.guild_id is None:
            self._rules.cache_clear()
        else:
            self.invalidate(event.guild_id)

    def invalidate(self, guild_id: int) -> None:
        self._rules.cache_invalidate(guild_id)

    async def close(self) -> None:
        self._closed = True
        self._unsubscribe()
        await self._rules.cache_close()
        self._send_times.clear()

    @staticmethod
    async def _load_rules(guild_id: int) -> tuple[frozenset[int], list[Rule]]:
        ignored, rows = await store.load_enabled(guild_id)
        rules = []
        for row in rows:
            try:
                rules.append(compile_rule(row.source))
            except SkrixError:
                _log.warning(
                    "Stored automation %r in guild %s could not compile",
                    row.name,
                    guild_id,
                )
        return ignored, rules

    def _reserve_send(self, guild_id: int) -> bool:
        now = monotonic()
        times = self._send_times.setdefault(guild_id, deque())
        self._send_times.move_to_end(guild_id)
        if len(self._send_times) > 1024:
            self._send_times.popitem(last=False)
        while times and now - times[0] >= _SEND_WINDOW:
            times.popleft()
        if len(times) >= _SEND_LIMIT:
            return False
        times.append(now)
        return True

    async def dispatch(
        self,
        event: Event,
        guild_id: int,
        values: dict[str, Any],
        *,
        source: rcrd.Message | None = None,
    ) -> None:
        if self._closed or not Database.is_initialized():
            return
        ignored, rules = await self._rules(guild_id)
        if source is not None and source.channel_id in ignored:
            return
        context = {
            "event": {"name": event.value},
            "guild": {"id": guild_id},
            "channel": {"id": source.channel_id} if source is not None else None,
            **values,
        }
        for rule in rules:
            try:
                sends = run_rule(rule, event, context)
                for send in sends:
                    await self._deliver(send, guild_id, ignored, source)
            except SkrixError:
                _log.debug(
                    "Automation %r in guild %s failed on %s", rule.name, guild_id, event
                )
            except rcrd.HTTPException as error:
                _log.warning(
                    "Delivery failed for automation %r in guild %s (%s)",
                    rule.name,
                    guild_id,
                    type(error).__name__,
                )

    async def _deliver(
        self,
        send: Send,
        guild_id: int,
        ignored: frozenset[int],
        source: rcrd.Message | None,
    ) -> None:
        target = send.destination(source.channel_id if source is not None else None)
        if self._closed or target in ignored or not self._reserve_send(guild_id):
            return
        channel = await source.get_channel() if source is not None else None
        if channel is None:
            channel = await self.bot.http.fetch_channel(target)
        if self._closed:
            return
        if channel.guild_id != guild_id or not isinstance(channel, rcrd.Messageable):
            raise SkrixError(
                "The destination must be a message channel in this server."
            )
        await channel.send(send.text, allowed_mentions={"parse": []})
