"""Run server automations using rcrd events and the shared database."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections import OrderedDict, deque
from time import monotonic
from typing import TYPE_CHECKING, Any

import rcrd
from async_lru import alru_cache

from PikiBot.API import (
    AutomationEvent,
    AutomationSignal,
    Database,
    DatabaseEvent,
    SystemAutomation,
)

from ..skrix.runtime import (
    Rule,
    Send,
    SkrixError,
    compile_rule,
    run_rule,
    run_system_rule,
)
from . import store

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_SEND_WINDOW = 10
_SEND_LIMIT = 5
_PUBLISH_DELAY = 2


class Automations:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._closed = False
        self._rules = alru_cache(maxsize=256, ttl=30)(self._load_rules)
        self._send_times: OrderedDict[int, deque[float]] = OrderedDict()
        self._unsubscribe = Database.events.subscribe("automations", self._on_change)
        # Compiled once for all the servers.
        self._system: dict[SystemAutomation, Rule] = {}
        self._publishing: asyncio.Task[None] | None = None
        self._running: set[asyncio.Task[None]] = set()
        bot.automations.attach(self)
        for event in bot.automations.events.values():
            try:
                self.add_event(event)
            except ValueError:
                _log.exception("An event of %s is not valid", event.extension)
        for automation in bot.automations.registered:
            try:
                self.add_system(automation)
            except ValueError:
                _log.exception("An automation of %s is not valid", automation.extension)

    # -- the automations of modules and plugins

    @property
    def system(self) -> list[tuple[SystemAutomation, Rule]]:
        return list(self._system.items())

    def add_system(self, automation: SystemAutomation) -> None:
        rule = compile_rule(
            automation.source, system=True, events=self.bot.automations.events
        )
        if any(
            other.extension == automation.extension and compiled.name == rule.name
            for other, compiled in self._system.items()
        ):
            raise ValueError(
                f"{automation.extension} already has an automation called {rule.name!r}."
            )
        self._system[automation] = rule
        self.publish()

    def remove_system(self, automation: SystemAutomation) -> None:
        if self._system.pop(automation, None) is not None:
            self.publish()

    def add_event(self, event: AutomationEvent) -> None:
        # Some words mean something else in Skrix, so check that it can be written.
        compile_rule(
            f"automation x:\n    trigger:\n        on {event.name}:\n            stop trigger\n",
            events=(event.name,),
        )
        self._events_changed()

    def remove_event(self, event: AutomationEvent) -> None:
        self._events_changed()

    def _events_changed(self) -> None:
        # The automations of the servers could need it, or not have it anymore.
        self._rules.cache_clear()
        self.publish()

    def dispatch_event(
        self, event: AutomationEvent, guild_id: int, values: dict[str, Any]
    ) -> None:
        task = asyncio.create_task(self._run_event(event.name, guild_id, values))
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    async def _run_event(
        self, event: str, guild_id: int, values: dict[str, Any]
    ) -> None:
        try:
            await self.dispatch(event, guild_id, values)
        except Exception:
            _log.exception("The automations of %r failed in guild %s", event, guild_id)

    def title(self, automation: SystemAutomation | AutomationEvent) -> str:
        """The name of the extension that registered it."""
        for extension in self.bot.extensions:
            if extension.contains(automation.module):
                return extension.info.name
        return automation.extension.partition(".")[2]

    def publish(self) -> None:
        """Save them soon for the dashboard. Several changes in a row are saved at once."""
        # While the bot starts there is no database, and this is called again once it is ready.
        if Database.is_initialized() and (
            self._publishing is None or self._publishing.done()
        ):
            self._publishing = asyncio.create_task(self._publish())

    async def _publish(self) -> None:
        def current() -> tuple[list[SystemAutomation], list[AutomationEvent]]:
            return list(self._system), list(self.bot.automations.events.values())

        saved = None
        while saved != current():
            await asyncio.sleep(_PUBLISH_DELAY)
            saved = current()
            try:
                await store.publish(
                    [
                        {
                            "extension": automation.extension[:100],
                            "name": rule.name,
                            "title": self.title(automation)[:100],
                            "source": automation.source,
                        }
                        for automation, rule in self._system.items()
                    ],
                    [
                        {
                            "name": event.name,
                            "title": self.title(event)[:100],
                            "label": event.label,
                            "member": event.member,
                            "variables": [
                                {
                                    "path": path,
                                    "label": item.label,
                                    "example": item.example,
                                }
                                for path, item in event.variables.items()
                            ],
                        }
                        for event in saved[1]
                    ],
                )
            except Exception:
                _log.exception("Could not save the system automations")
                return

    async def _dispatch_system(
        self,
        event: str,
        guild_id: int,
        context: dict[str, Any],
        disabled: frozenset[tuple[str, str]],
    ) -> None:
        for automation, rule in self.system:
            if (
                event not in rule.handlers
                or (automation.extension, rule.name) in disabled
            ):
                continue
            if not await self.bot.switches.is_enabled(guild_id, automation.module):
                continue
            try:
                for data in run_system_rule(rule, event, context):
                    await automation.callback(
                        # A copy, as the others read the same values.
                        AutomationSignal(
                            str(event), guild_id, data, copy.deepcopy(context)
                        )
                    )
            except Exception:
                _log.exception(
                    "Automation %r of %s failed on %s",
                    rule.name,
                    automation.extension,
                    event,
                )

    # -- the automations of the servers

    def _on_change(self, event: DatabaseEvent) -> None:
        if event.guild_id is None:
            self._rules.cache_clear()
        else:
            self.invalidate(event.guild_id)

    def invalidate(self, guild_id: int) -> None:
        self._rules.cache_invalidate(guild_id)

    async def close(self) -> None:
        self._closed = True
        self.bot.automations.attach(None)
        if self._publishing is not None:
            self._publishing.cancel()
            await asyncio.gather(self._publishing, return_exceptions=True)
        for task in tuple(self._running):
            task.cancel()
        await asyncio.gather(*self._running, return_exceptions=True)
        self._unsubscribe()
        await self._rules.cache_close()
        self._send_times.clear()

    async def _load_rules(
        self,
        guild_id: int,
    ) -> tuple[frozenset[int], list[Rule], frozenset[tuple[str, str]]]:
        ignored, rows = await store.load_enabled(guild_id)
        disabled = await store.disabled_system(guild_id)
        events = self.bot.automations.events
        rules = []
        for row in rows:
            try:
                rules.append(compile_rule(row.source, events=events))
            except SkrixError:
                _log.warning(
                    "Stored automation %r in guild %s could not compile",
                    row.name,
                    guild_id,
                )
        return ignored, rules, disabled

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
        event: str,
        guild_id: int,
        values: dict[str, Any],
        *,
        source: rcrd.Message | None = None,
    ) -> None:
        if self._closed or not Database.is_initialized():
            return
        ignored, rules, disabled = await self._rules(guild_id)
        if source is not None and source.channel_id in ignored:
            return
        if not await self.bot.switches.is_enabled(guild_id, __name__):
            rules = []  # the ones of the other modules still work
        context = {
            "event": {"name": str(event)},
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
        await self._dispatch_system(event, guild_id, context, disabled)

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
