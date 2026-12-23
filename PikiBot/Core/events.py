"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import asyncpg
import sqlalchemy
from sqlalchemy.dialects.postgresql.asyncpg import dialect as asyncpg_dialect

_log = logging.getLogger(__name__)

CHANNEL = "pikibot_events"
_KEEPALIVE = 60
_MAX_DELAY = 60


@dataclass(frozen=True)
class DatabaseEvent:
    """Something changed in the database, from the bot or from anywhere else.

    Attributes
    ----------
    topic: :class:`str`
        What changed, such as ``automations``.
    guild_id: :class:`int` | :data:`None`
        The server whose data changed. It is ``None`` when changes may have been missed, such as
        after reconnecting, so everything that depends on the topic has to be read again.
    """

    topic: str
    guild_id: int | None


type EventCallback = Callable[[DatabaseEvent], Awaitable[None] | None]


def direct_url(url: sqlalchemy.engine.URL) -> sqlalchemy.engine.URL:
    """The URL without Neon's connection pooler, which does not support ``LISTEN``."""
    host = url.host or ""
    if not host.endswith(".neon.tech"):
        return url
    endpoint, _, domain = host.partition(".")
    return url.set(host=f"{endpoint.removesuffix('-pooler')}.{domain}")


def _parse(payload: str) -> DatabaseEvent | None:
    # Any role of the database can send notifications, so nothing in them is trusted.
    try:
        data = json.loads(payload)
        topic, guild = data["topic"], data["guild"]
        if not isinstance(topic, str):
            return None
        return DatabaseEvent(topic, None if guild is None else int(guild))
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


class DatabaseEvents:
    """Receives the changes that PostgreSQL announces with ``NOTIFY``.

    Triggers send only the topic and the ID of the server, never data, because every role that can
    connect to the database can listen to them. Read the current data from the tables instead.

    Examples
    --------
    Clearing a cache ::

        unsubscribe = Database.events.subscribe("automations", on_change)
    """

    def __init__(self) -> None:
        self._callbacks: dict[str, list[EventCallback]] = {}
        self._task: asyncio.Task[None] | None = None
        self._running: set[asyncio.Future[None]] = set()

    def subscribe(self, topic: str, callback: EventCallback) -> Callable[[], None]:
        """Call a function or coroutine function when a topic changes.

        This can be used before connecting to the database.

        Returns
        -------
        Callable[[], :data:`None`]
            A function that removes the subscription.
        """
        callbacks = self._callbacks.setdefault(topic, [])
        callbacks.append(callback)

        def unsubscribe() -> None:
            with suppress(ValueError):
                callbacks.remove(callback)

        return unsubscribe

    def start(self, url: str | sqlalchemy.engine.URL) -> None:
        """Start listening, using its own connection. It reconnects automatically.

        The URL cannot go through a connection pooler.
        """
        if self._task is not None:
            raise RuntimeError("Already listening to the database events")
        target = sqlalchemy.make_url(url)
        self._task = asyncio.create_task(self._run(target), name="database-events")

    async def close(self) -> None:
        """Stop listening. Subscriptions are kept."""
        tasks = [*self._running]
        if self._task is not None:
            tasks.append(self._task)
            self._task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, url: sqlalchemy.engine.URL) -> None:
        _, options = asyncpg_dialect().create_connect_args(url)
        # These belong to SQLAlchemy, not to asyncpg.
        for name in ("prepared_statement_cache_size", "prepared_statement_name_func"):
            options.pop(name, None)
        delay = 1
        while True:
            try:
                await self._listen(options)
                delay = 1
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
                # The message could include details of the connection.
                _log.warning(
                    "Could not listen to the database events (%s), retrying in %ss",
                    type(error).__name__,
                    delay,
                )
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, _MAX_DELAY)

    async def _listen(self, options: dict[str, Any]) -> None:
        """Listen until the connection is lost."""
        connection = await asyncpg.connect(**options, timeout=30)
        try:
            lost = asyncio.Event()
            connection.add_termination_listener(lambda _: lost.set())
            await connection.add_listener(CHANNEL, self._on_notification)
            _log.info("Listening to the database events.")
            # Changes made while it was not listening are not sent again.
            for topic in tuple(self._callbacks):
                self._dispatch(DatabaseEvent(topic, None))
            while not lost.is_set():
                try:
                    await asyncio.wait_for(lost.wait(), _KEEPALIVE)
                except TimeoutError:
                    await connection.execute("SELECT 1", timeout=10)
            _log.info("The connection for the database events was lost, reconnecting.")
        finally:
            connection.terminate()

    def _on_notification(self, *args: Any) -> None:
        event = _parse(args[3])
        if event is None:
            _log.debug("Ignoring a malformed database event")
            return
        self._dispatch(event)

    def _dispatch(self, event: DatabaseEvent) -> None:
        for callback in tuple(self._callbacks.get(event.topic, ())):
            try:
                result = callback(event)
            except Exception:
                _log.exception("A callback of the topic %r failed", event.topic)
                continue
            if inspect.isawaitable(result):
                task = asyncio.ensure_future(self._wait(event, result))
                self._running.add(task)
                task.add_done_callback(self._running.discard)

    @staticmethod
    async def _wait(event: DatabaseEvent, result: Awaitable[None]) -> None:
        try:
            await result
        except Exception:
            _log.exception("A callback of the topic %r failed", event.topic)
