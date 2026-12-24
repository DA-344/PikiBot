"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fake_discord import GUILD
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from PikiBot.API import (
    Database,
    DatabaseEvent,
    GuildCache,
    notify_changes,
    stop_notifying_changes,
)

OTHER_GUILD = GUILD + 1
TOPIC = "example"


def change(guild_id: int | None) -> None:
    Database.events._dispatch(DatabaseEvent(TOPIC, guild_id))


class Reader:
    def __init__(self) -> None:
        self.value = "old"
        self.reads: list[int] = []
        self.wait: asyncio.Event | None = None

    async def __call__(self, guild_id: int) -> str:
        self.reads.append(guild_id)
        value = self.value
        if self.wait is not None:
            await self.wait.wait()
        return value


# -- cache


def test_a_server_is_read_once_until_it_changes() -> None:
    async def main() -> None:
        read = Reader()
        cache = GuildCache(TOPIC, read)
        assert not read.reads
        assert await asyncio.gather(*(cache.get(GUILD) for _ in range(20))) == (
            ["old"] * 20
        )
        await cache.get(OTHER_GUILD)
        assert read.reads == [GUILD, OTHER_GUILD] and cache.size == 2

        read.value = "new"
        change(GUILD)
        assert await cache.get(GUILD) == "new"
        assert await cache.get(OTHER_GUILD) == "old"
        change(None)  # after reconnecting
        assert cache.size == 0 and await cache.get(OTHER_GUILD) == "new"
        await cache.close()

    asyncio.run(main())


@pytest.mark.parametrize("changed", [GUILD, None])
def test_what_was_being_read_when_it_changed_is_not_kept(changed: int | None) -> None:
    async def main() -> None:
        read = Reader()
        cache = GuildCache(TOPIC, read)
        read.wait = asyncio.Event()
        reading = asyncio.create_task(cache.get(GUILD))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert read.reads == [GUILD]
        read.value = "new"
        change(changed)
        read.wait.set()
        assert await reading == "old"
        assert await cache.get(GUILD) == "new"
        await cache.close()

    asyncio.run(main())


def test_errors_are_not_kept() -> None:
    async def main() -> None:
        broken = True

        async def read(guild_id: int) -> int:
            if broken:
                raise OSError
            return guild_id

        cache = GuildCache(TOPIC, read)
        with pytest.raises(OSError):
            await cache.get(GUILD)
        broken = False
        assert await cache.get(GUILD) == GUILD
        await cache.close()

    asyncio.run(main())


def test_it_has_limits() -> None:
    async def main() -> None:
        read = Reader()
        cache = GuildCache(TOPIC, read, maxsize=2, ttl=0.05)
        for guild_id in (1, 2, 3):
            await cache.get(guild_id)
        assert cache.size == 2
        await asyncio.sleep(0.2)
        assert cache.size == 0
        await cache.close()

    asyncio.run(main())


def test_it_stops_listening() -> None:
    async def main() -> None:
        before = len(Database.events._callbacks.get(TOPIC, ()))
        detached, closed = (GuildCache(TOPIC, Reader()) for _ in range(2))
        await detached.get(GUILD)
        await closed.get(GUILD)
        assert len(Database.events._callbacks[TOPIC]) == before + 2
        detached.detach()
        await closed.close()
        assert len(Database.events._callbacks[TOPIC]) == before
        assert detached.size == closed.size == 0

    asyncio.run(main())


# -- triggers


@pytest.mark.parametrize("topic", ["", "Upper", "a'b", "a b", "a" * 41])
def test_topics_are_checked(topic: str) -> None:
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True}
    )
    with Operations.context(context), pytest.raises(ValueError, match="valid topic"):
        notify_changes("example", topic)


def test_triggers(database_url: str) -> None:
    table = 'Notify "test"'  # it has to be quoted
    quoted = '"Notify ""test"""'
    longest = "a" * 40

    async def main() -> None:
        engine = create_async_engine(database_url)
        received: list[tuple[str, int | None]] = []
        unsubscribe = [
            Database.events.subscribe(
                topic, lambda event: received.append((event.topic, event.guild_id))
            )
            for topic in (TOPIC, longest)
        ]

        async def migrate(*steps: Callable[[], None]) -> None:
            def run(connection: Any) -> None:
                with Operations.context(MigrationContext.configure(connection)):
                    for step in steps:
                        step()

            async with engine.begin() as connection:
                await connection.run_sync(run)

        async def sql(*queries: str) -> list[tuple[str, int | None]]:
            """What is announced by a transaction."""
            received.clear()
            async with engine.begin() as connection:
                for query in queries:
                    await connection.execute(text(query))
            # They arrive in order, so nothing else can come after this one.
            async with engine.begin() as connection:
                await connection.execute(
                    text("SELECT pg_notify('pikibot_events', :payload)"),
                    {"payload": json.dumps({"topic": TOPIC, "guild": "1"})},
                )
            async with asyncio.timeout(5):
                while (TOPIC, 1) not in received:
                    await asyncio.sleep(0.01)
            return sorted(received[:-1])

        try:
            async with engine.begin() as connection:
                await connection.execute(text(f"DROP TABLE IF EXISTS {quoted}"))
                await connection.execute(
                    text(f'CREATE TABLE {quoted} (id bigint, name text, "Seen" int)')
                )
            every = lambda: notify_changes(table, TOPIC, guild_column="id")  # noqa: E731
            some = lambda: notify_changes(  # noqa: E731
                table, longest, guild_column="id", columns=["name", "Seen"]
            )
            await migrate(every, some, every, some)  # repeating it changes nothing

            Database.events.start(database_url)
            async with asyncio.timeout(5):
                while len(received) < 2:  # it is listening
                    await asyncio.sleep(0.01)

            both = [(longest, GUILD), (TOPIC, GUILD)]
            insert = f"INSERT INTO {quoted} VALUES ({GUILD}, 'a', 0)"
            assert await sql(insert) == both
            assert await sql(f"UPDATE {quoted} SET name = name") == []
            assert await sql(f"UPDATE {quoted} SET name = NULL") == both
            assert await sql(f'UPDATE {quoted} SET "Seen" = 1') == both
            assert await sql(f"UPDATE {quoted} SET id = {OTHER_GUILD}") == [
                (TOPIC, OTHER_GUILD)
            ]
            assert await sql(f"DELETE FROM {quoted}") == [
                (longest, OTHER_GUILD),
                (TOPIC, OTHER_GUILD),
            ]
            assert await sql(insert, insert, insert) == both  # once per transaction

            # Another extension that uses it can be removed without breaking this one.
            await migrate(lambda: stop_notifying_changes(table, longest))
            assert await sql(insert) == [(TOPIC, GUILD)]
            await migrate(lambda: stop_notifying_changes(table, TOPIC))
            assert await sql(insert) == []
        finally:
            for remove in unsubscribe:
                remove()
            await Database.events.close()
            async with engine.begin() as connection:
                await connection.execute(text(f"DROP TABLE IF EXISTS {quoted}"))
            await engine.dispose()

    asyncio.run(main())
