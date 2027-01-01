"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import GUILD
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from test_switches import OTHER_GUILD, message

from PikiBot.API import (
    Context,
    Database,
    DatabaseEvent,
    PikiBot,
    describe_commands,
    group,
)
from PikiBot.Core.docs import docs_path

URL = "https://example.com"
MODULES = ("Automations", "Economy", "Giveaways", "Support", "Tinker")


class Source:
    """The dashboard, without a database."""

    def __init__(self) -> None:
        self.prefixes: dict[int, str] = {GUILD: "?"}
        self.reads: list[int] = []
        self.broken = False

    async def prefix(self, guild_id: int) -> str | None:
        self.reads.append(guild_id)
        await asyncio.sleep(0)
        if self.broken:
            raise OSError
        return self.prefixes.get(guild_id)


def make(prefix: Any = "!") -> PikiBot:
    bot = PikiBot(
        prefix=prefix,
        intents=rcrd.default_intents(),
        create_db_tables=False,
        dashboard_url=f"{URL}/",
    )
    gateway: Any = SimpleNamespace(
        http=rcrd.Http("token"), cache=None, authenticated_user=None
    )
    bot._gateway = gateway
    return bot


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> Source:
    monkeypatch.setattr(Database, "is_initialized", lambda: True)
    return Source()


def test_commands_use_the_prefix_of_the_server(source: Source) -> None:
    async def main() -> None:
        bot, calls = make(), []

        @bot.prefix_command()
        async def ping(ctx: Context) -> None:
            calls.append(ctx.guild_id)

        async def use(content: str, guild_id: int | None) -> bool:
            calls.clear()
            await bot._run_text(message(bot, content, guild_id))
            return bool(calls)

        bot.prefixes.attach(source)
        assert await use("?ping", GUILD) and not await use("!ping", GUILD)
        for guild_id in (OTHER_GUILD, None):
            assert await use("!ping", guild_id) and not await use("?ping", guild_id)
        assert source.reads == [GUILD, OTHER_GUILD]  # once for each server

        source.prefixes = {OTHER_GUILD: "p!"}
        Database.events._dispatch(DatabaseEvent("settings", GUILD))
        assert await use("!ping", GUILD) and await use("!ping", OTHER_GUILD)
        Database.events._dispatch(DatabaseEvent("settings", None))
        assert await use("p!ping", OTHER_GUILD)
        bot.prefixes.attach(None)

    asyncio.run(main())


def test_a_broken_database_uses_the_default(source: Source) -> None:
    async def main() -> None:
        bot = make(("!", "."))
        source.broken = True
        bot.prefixes.attach(source)
        for _ in range(3):
            assert await bot.prefixes.shown(GUILD) == "!"
        assert source.reads == [GUILD]  # it is not asked again for a while
        assert await bot.prefixes.resolve(message(bot, "x", GUILD)) == ("!", ".")
        bot.prefixes.attach(None)

    asyncio.run(main())


def test_without_a_prefix_there_are_no_text_commands() -> None:
    assert make(None).prefix is None


async def _help(bot: PikiBot, content: str, permissions: int = 0) -> list[Any]:
    """Use the help, and return the arguments of each answer."""
    sent: list[Any] = []

    async def respond(self: Any, content: str = "", **options: Any) -> None:
        sent.append({"content": content, **options})

    async def ids(_: Any) -> dict[str, int]:
        return {}

    patch = pytest.MonkeyPatch()
    member = SimpleNamespace(permissions=permissions)
    patch.setattr(Context, "respond", respond)
    patch.setattr(Context, "member", property(lambda _: member))
    patch.setattr(bot.commands, "fetch_ids", ids)
    try:
        await bot._run_text(message(bot, content, GUILD))
    finally:
        patch.undo()
    return sent


def test_help(source: Source) -> None:
    async def main() -> None:
        bot = make()
        await bot.load_extension(bot.DEFAULT_MODULES_PATH / "Economy")
        bot.prefixes.attach(source)
        try:
            assert await _help(bot, "!help") == []

            card, row = (await _help(bot, "?help company job take"))[-1]["components"]
            assert "`?company job take <job_id>`" in str(card.to_dict())
            assert "!eco" not in str(card.to_dict())
            links = [button["url"] for button in row.to_dict()["components"]]
            assert links == [
                f"{URL}/",
                f"{URL}/docs/economy?prefix=%3F#company-job-take",
            ]

            # Whoever manages the server goes to its page.
            manager = int(rcrd.Permissions.MANAGE_GUILD)
            for text_, page in (("", "/docs"), (" economy", "/docs/economy")):
                sent = await _help(bot, f"?help{text_}", manager)
                rows = [part for one in sent for part in one["components"][1:]]
                assert len(rows) == 1  # only in the last message
                links = [button["url"] for button in rows[0].to_dict()["components"]]
                assert links == [
                    f"{URL}/servers/{GUILD}",
                    f"{URL}{page}?prefix=%3F",
                ]

            bot.dashboard_url = None
            assert len((await _help(bot, "?help"))[-1]["components"]) == 1
        finally:
            bot.prefixes.attach(None)
            await bot.unload_extension("Economy")

    asyncio.run(main())


async def _describe_modules() -> None:
    """Print what the dashboard gets with every module, and where a hidden command leads."""
    bot = make()

    @bot.prefix_command()
    async def hostonly(ctx: Context) -> None: ...

    for name in MODULES:
        await bot.load_extension(bot.DEFAULT_MODULES_PATH / name)
    tinker = next(n for n in bot.commands.walk() if n.name == "tinker")
    print(json.dumps([describe_commands(bot), docs_path(bot, tinker)]))


def test_docs() -> None:
    # Loading and unloading the modules here would replace the ones that other tests imported.
    code = "import asyncio, test_prefixes as t; asyncio.run(t._describe_modules())"
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, sys.path))},
        capture_output=True,
        text=True,
        check=True,
    )
    docs, hidden_path = json.loads(done.stdout.splitlines()[-1])
    assert hidden_path == "/docs"
    assert docs["prefix"] == "!"
    assert docs["languages"][0] == "en"
    sections = {section["key"]: section for section in docs["sections"]}
    assert sections.keys() == {
        "",
        *(f"Modules.{name}" for name in MODULES if name != "Tinker"),
    }
    assert [item["name"] for item in sections[""]["commands"]] == ["help"]
    assert "hostonly" not in str(docs) and "tinker" not in str(docs)

    found = {
        item["name"]: item
        for section in docs["sections"]
        for item in section["commands"]
    }
    assert found["eco"]["callback"] == "eco menu"
    assert found["eco"]["aliases"] == ["economy"]
    assert found["automation list"]["permissions"] == ["manage_guild"]
    assert not found["automation list"]["text"]
    start = found["giveaway start"]
    assert start["slash"] and start["text"]
    assert "``giveaway start 2h 3 Discord Nitro``" in start["help"]
    assert start["options"][3] == {
        "name": "channel",
        "description": "Where people enter. It is this channel by default",
        "type": "channel",
        "required": False,
        "variadic": False,
        "choices": [],
    }
    assert found["Manage giveaway"]["kind"] == "message_menu"


def test_commands_of_one_server_are_not_public() -> None:
    bot = make()

    @group("private", "Only here", guilds=[GUILD])
    async def private(ctx: Context) -> None: ...

    bot.add(private)
    assert "private" not in str(describe_commands(bot))


# -- with a database


def test_the_dashboard_stores_them(database_url: str) -> None:
    async def sql(query: str) -> Any:
        async with Database.acquire() as session:
            return await session.execute(text(query))

    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        Database.events.start(database_url)
        bot = make()
        try:
            await sql("DELETE FROM dashboard_settings")
            await sql("DELETE FROM dashboard_docs")
            await bot.load_extension(bot.DEFAULT_MODULES_PATH / "Dashboard")
            await asyncio.sleep(2.5)
            saved = (await sql("SELECT data FROM dashboard_docs")).scalar_one()
            assert saved == describe_commands(bot)

            assert await bot.prefixes.shown(GUILD) == "!"
            for query, expected in (
                (f"INSERT INTO dashboard_settings VALUES ({GUILD}, '?')", "?"),
                ("UPDATE dashboard_settings SET prefix = 'p!'", "p!"),
                ("DELETE FROM dashboard_settings", "!"),
            ):
                await sql(query)
                async with asyncio.timeout(3):  # the event of the trigger arrives
                    while await bot.prefixes.shown(GUILD) != expected:
                        await asyncio.sleep(0.02)
            with pytest.raises(IntegrityError):
                await sql(f"INSERT INTO dashboard_settings VALUES ({GUILD}, '')")
        finally:
            await bot.unload_extension("Dashboard")
            await Database.close()

    asyncio.run(main())
