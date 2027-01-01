"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import GUILD, USER
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from PikiBot.API import (
    Context,
    Database,
    DatabaseEvent,
    ModuleDisabled,
    PikiBot,
    PikiBundle,
    ignores_switch,
    prefix_command,
)
from PikiBot.Modules.Giveaways.core import store as giveaways

OTHER_GUILD = GUILD + 1
KEY = "Plugins.Example"
MODULE = f"PikiBot.{KEY}.main"
DASHBOARD = PikiBot.DEFAULT_MODULES_PATH / "Dashboard"


class Example(PikiBundle, name="Example"):
    def __init__(self) -> None:
        self.calls: list[str] = []

    @rcrd.listen("MESSAGE_CREATE")
    async def on_message(self, message: rcrd.Message) -> None:
        self.calls.append("event")

    @rcrd.listen("MESSAGE_CREATE")
    @ignores_switch
    async def always(self, message: rcrd.Message) -> None:
        self.calls.append("always")

    @rcrd.component_listener("ex:{number}")
    async def button(self, interaction: rcrd.Interaction, number: int) -> None:
        self.calls.append(f"button {number}")

    @rcrd.modal_listener("form:{number}")
    async def form(self, interaction: rcrd.Interaction, number: int) -> None:
        self.calls.append(f"form {number}")

    @prefix_command()
    async def play(self, ctx: Context) -> None:
        self.calls.append("command")


Example.__module__ = MODULE


class Source:
    """The dashboard, without a database."""

    def __init__(self) -> None:
        self.off = {GUILD: frozenset({KEY})}
        self.reads: list[int] = []
        self.published = 0
        self.broken = False

    async def disabled_modules(self, guild_id: int) -> frozenset[str]:
        self.reads.append(guild_id)
        await asyncio.sleep(0)
        if self.broken:
            raise OSError
        return self.off.get(guild_id, frozenset())

    async def disabled_guilds(self, module: str) -> frozenset[int]:
        return frozenset(guild for guild, off in self.off.items() if module in off)

    def publish(self) -> None:
        self.published += 1


def message(bot: PikiBot, content: str, guild_id: int | None) -> rcrd.Message:
    data = {
        "id": "5",
        "channel_id": "200",
        "guild_id": None if guild_id is None else str(guild_id),
        "author": {
            "id": str(USER),
            "username": "alex",
            "discriminator": "0",
            "avatar": None,
        },
        "content": content,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
    }
    return rcrd.Message.from_dict(data, bot.http)


class Interaction(SimpleNamespace):
    def __init__(self, custom_id: str, guild_id: int | None) -> None:
        super().__init__(
            custom_id=custom_id,
            modal_values={},
            guild_id=guild_id,
            data=SimpleNamespace(component_type=rcrd.ComponentType.BUTTON),
            answers=[],
        )

    async def respond(self, content: str, *, ephemeral: bool) -> None:
        assert ephemeral
        self.answers.append(content)


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(Database, "is_initialized", lambda: True)

    def start(scenario: Callable[[PikiBot, Example, Source], Awaitable[None]]) -> None:
        async def main() -> None:
            bot = PikiBot(
                prefix="!",
                intents=rcrd.default_intents(),
                help_command=None,
                create_db_tables=False,
            )
            # Nothing is requested, but messages need it.
            gateway: Any = SimpleNamespace(http=rcrd.Http("token"), cache=None)
            bot._gateway = gateway
            bundle, source = Example(), Source()
            bot.add(bundle)
            bot.switches.attach(source)
            try:
                await scenario(bot, bundle, source)
            finally:
                bot.switches.attach(None)

        asyncio.run(main())

    return start


async def settle(bot: PikiBot) -> None:
    while bot._tasks:
        await asyncio.gather(*bot._tasks)


def test_events(run: Any) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        bot.dispatch("MESSAGE_CREATE", message(bot, "hi", GUILD))
        await settle(bot)
        assert bundle.calls == ["always"]
        for guild_id in (OTHER_GUILD, None):
            bundle.calls.clear()
            bot.dispatch("MESSAGE_CREATE", message(bot, "hi", guild_id))
            await settle(bot)
            assert sorted(bundle.calls) == ["always", "event"]

    run(scenario)


def test_buttons_and_forms(run: Any) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        for use, custom_id in (
            (bot._run_component, "ex:1"),
            (bot._run_modal, "form:1"),
        ):
            off: Any = Interaction(custom_id, GUILD)
            await use(off)
            assert bundle.calls == [] and "Example is turned off" in off.answers[0]
            spanish: Any = Interaction(custom_id, GUILD)
            with bot.use_locale("es"):
                await use(spanish)
                await bot.commands.on_error(spanish, ModuleDisabled("Example"))
            for answer in spanish.answers:
                assert "El módulo Example está apagado" in answer
            assert len(spanish.answers) == 2
            on: Any = Interaction(custom_id, OTHER_GUILD)
            await use(on)
            assert on.answers == [] and bundle.calls.pop()

    run(scenario)


def test_commands(run: Any) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        failed: list[Exception] = []

        async def on_error(target: Any, error: Exception) -> None:
            failed.append(error)

        bot.commands.on_error = on_error
        await bot._run_text(message(bot, "!play", GUILD))
        assert bundle.calls == [] and isinstance(failed[0], ModuleDisabled)
        await bot._run_text(message(bot, "!play", OTHER_GUILD))
        assert bundle.calls == ["command"] and len(failed) == 1

        answers: list[str] = []

        async def respond(content: str, **_: Any) -> None:
            answers.append(content)

        del bot.commands.on_error
        await bot.commands.on_error(SimpleNamespace(respond=respond), failed[0])
        assert "turned off" in answers[0]
        with pytest.raises(ZeroDivisionError):
            await bot.commands.on_error(None, ZeroDivisionError())

    run(scenario)


def test_cache(run: Any) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        async def enabled(guild_id: int = GUILD) -> bool:
            return await bot.switches.is_enabled(guild_id, MODULE)

        assert source.reads == []  # nothing is read until a server needs it
        assert await asyncio.gather(*(enabled() for _ in range(50))) == [False] * 50
        assert await enabled(OTHER_GUILD)
        assert source.reads == [GUILD, OTHER_GUILD]

        source.off = {OTHER_GUILD: frozenset({KEY})}
        Database.events._dispatch(DatabaseEvent("modules", GUILD))
        assert await enabled() and await enabled(OTHER_GUILD)
        assert source.reads == [GUILD, OTHER_GUILD, GUILD]
        Database.events._dispatch(DatabaseEvent("modules", None))  # after reconnecting
        assert await enabled() and not await enabled(OTHER_GUILD)

        assert await bot.switches.is_enabled(OTHER_GUILD, "PikiBot.Core.bot")
        assert await bot.switches.disabled_guilds(MODULE) == {OTHER_GUILD}

    run(scenario)


def test_a_broken_database_does_not_turn_anything_off(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        source.broken = True
        for _ in range(5):
            assert await bot.switches.is_enabled(GUILD, MODULE)
        assert len(source.reads) == 1  # it is not asked again for a while
        source.broken = False
        monkeypatch.setattr(bot.switches, "_retry_at", 0)
        assert not await bot.switches.is_enabled(GUILD, MODULE)

    run(scenario)


def test_always_enabled(run: Any) -> None:
    async def scenario(bot: PikiBot, bundle: Example, source: Source) -> None:
        source.off = {GUILD: frozenset({"Modules.Dashboard"})}
        bot.switches.attach(None)
        await bot.load_extension(DASHBOARD)
        bot.switches.attach(source)
        module = "PikiBot.Modules.Dashboard.main"
        assert await bot.switches.is_enabled(GUILD, module)
        assert await bot.switches.disabled_guilds(module) == frozenset()
        await bot.unload_extension("Dashboard")

    run(scenario)


# -- with a database


def test_the_dashboard_stores_them(
    database_url: str,
) -> None:
    async def sql(query: str) -> list[Any]:
        async with Database.acquire() as session:
            result = await session.execute(text(query))
            return [tuple(row) for row in result] if result.returns_rows else []  # ty: ignore[missing-attribute]

    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        Database.events.start(database_url)
        bot = PikiBot(prefix="!", intents=rcrd.default_intents())
        try:
            await sql("DELETE FROM dashboard_module_disabled")
            for name in ("Dashboard", "Economy", "Tinker"):
                await bot.load_extension(bot.DEFAULT_MODULES_PATH / name)
            module = "PikiBot.Modules.Economy.main"
            await asyncio.sleep(2.5)
            assert await sql("SELECT extension, name FROM dashboard_module") == [
                ("Modules.Economy", "Economy")
            ]
            assert await bot.switches.is_enabled(GUILD, module)
            for query, expected in (
                (
                    f"INSERT INTO dashboard_module_disabled VALUES ({GUILD}, 'Modules.Economy')",
                    False,
                ),
                ("DELETE FROM dashboard_module_disabled", True),
            ):
                await sql(query)
                async with asyncio.timeout(3):  # the event of the trigger arrives
                    while await bot.switches.is_enabled(GUILD, module) is not expected:
                        await asyncio.sleep(0.02)
        finally:
            for name in ("Tinker", "Economy", "Dashboard"):
                await bot.unload_extension(name)
            await Database.close()

    asyncio.run(main())


def test_giveaways_wait_while_off(database_url: str) -> None:
    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        try:
            async with Database.acquire() as session:
                await session.execute(text("DELETE FROM giveaways_giveaway"))
                for guild_id in (GUILD, OTHER_GUILD):
                    await session.execute(
                        text(
                            "INSERT INTO giveaways_guild (id) VALUES (:id) ON CONFLICT DO NOTHING"
                        ),
                        {"id": guild_id},
                    )
            now = giveaways._now()
            for guild_id in (GUILD, OTHER_GUILD):
                found = await giveaways.create(
                    guild_id=guild_id,
                    channel_id=200,
                    host_id=USER,
                    prize="Prize",
                    duration=60,
                    options=giveaways.Options(),
                )
                async with Database.acquire() as session:
                    await session.execute(
                        text(
                            "UPDATE giveaways_giveaway SET status = 'drawing' WHERE id = :id"
                        ),
                        {"id": found},
                    )
            every = await giveaways.pending(now)
            some = await giveaways.pending(now, {GUILD})
            assert len(every.ids) == 2 and len(some.ids) == 1
            assert (await giveaways.get(some.ids[0])).guild_id == OTHER_GUILD
        finally:
            await Database.close()

    asyncio.run(main())


def test_without_the_migration(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        # Unloading the extension in other tests forgets its models.
        from PikiBot.Modules.Dashboard.core.modules import ModuleStore

        rename = "ALTER TABLE {} RENAME TO {}"
        names = ("dashboard_module_disabled", "module_disabled_moved")
        bot: Any = SimpleNamespace(extensions=[])
        try:
            async with Database.acquire() as session:
                await session.execute(text(rename.format(*names)))
            try:
                modules = ModuleStore(bot)
                assert await modules.disabled_modules(GUILD) == frozenset()
                assert await modules.disabled_guilds("Modules.Economy") == frozenset()
            finally:
                async with Database.acquire() as session:
                    await session.execute(text(rename.format(*reversed(names))))
        finally:
            await Database.close()

    asyncio.run(main())
    assert caplog.text.count("until the database is updated") == 1
