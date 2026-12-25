"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import GUILD, ME, USER
from test_switches import MODULE, OTHER_GUILD, Source, message

from PikiBot.API import Context, Database, PikiBot, PikiBundle, group
from PikiBot.Core.help import PikiHelpCommand
from PikiBot.Modules.Tinker.core.invoke import copy_message

OWNER, ADMIN, READER, INVITED = 50, 51, 52, 53


def user(user_id: int) -> dict[str, Any]:
    return {
        "id": str(user_id),
        "username": f"name{user_id}",
        "discriminator": "0",
        "avatar": None,
    }


def team_member(user_id: int, role: str, state: int = 2) -> dict[str, Any]:
    return {
        "membership_state": state,
        "team_id": "9",
        "user": user(user_id),
        "role": role,
    }


APPLICATION = {
    "id": str(ME),
    "name": "Piki",
    "icon": None,
    "description": "",
    "bot_public": True,
    "bot_require_code_grant": False,
    "verify_key": "",
    "flags": 0,
    "owner": user(1000),
    "team": {
        "id": "9",
        "icon": None,
        "name": "Team",
        "owner_user_id": str(OWNER),
        "members": [
            team_member(OWNER, "admin"),
            team_member(ADMIN, "developer"),
            team_member(READER, "read_only"),
            team_member(INVITED, "admin", 1),
        ],
    },
}


class Api:
    """The few routes of Discord that these tests need."""

    def __init__(self) -> None:
        self.url = ""
        self.requests: list[tuple[str, Any]] = []
        self.routes: dict[str, Any] = {
            "/users/@me": {**user(ME), "bot": True},
            "/applications/@me": APPLICATION,
        }

    def respond(self, method: str, path: str, body: Any) -> Any:
        """The answer to a request, or ``None`` if it does not have one."""
        return self.routes.get(path)

    def count(self, path: str) -> int:
        return sum(used == path for used, _ in self.requests)

    async def answer(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
        size = next(
            (
                int(line.partition(":")[2])
                for line in head.splitlines()
                if line.startswith("content-length:")
            ),
            0,
        )
        body = await reader.readexactly(size)
        method, path = head.split()[:2]
        sent = json.loads(body) if body else None
        self.requests.append((path, sent))
        found = self.respond(method, path.partition("?")[0], sent)
        data = b"" if found is None else json.dumps(found).encode()
        status = "200 OK" if data else "204 No Content"
        writer.write(
            f"HTTP/1.1 {status}\r\ncontent-type: application/json\r\n"
            f"content-length: {len(data)}\r\nconnection: close\r\n\r\n".encode()
            + data
        )
        await writer.drain()
        writer.close()


@asynccontextmanager
async def connected(
    api: Api | None = None, **options: Any
) -> AsyncGenerator[tuple[PikiBot, Api]]:
    """A bot that is logged in to a server of this computer."""
    api = api or Api()
    async with await asyncio.start_server(api.answer, "127.0.0.1", 0) as server:
        api.url = "http://127.0.0.1:{}".format(server.sockets[0].getsockname()[1])
        bot = PikiBot(
            prefix="!",
            intents=rcrd.default_intents(),
            help_command=None,
            auto_load_default_modules=False,
            auto_load_plugins=False,
            base_url=api.url,
            max_retries=0,
            **options,
        )
        await bot.login("token")
        try:
            yield bot, api
        finally:
            bot.switches.attach(None)
            await bot.close()


@pytest.fixture(autouse=True)
def initialized(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(Database, "is_initialized", lambda: True)
    yield


class Songs(PikiBundle, name="Songs"):
    @group("song", "Songs", aliases=("songs",))
    async def song(self, ctx: Context) -> None: ...

    @song.duet()
    async def play(self, ctx: Context, name: str) -> None: ...

    @play.autocomplete("name")
    async def names(self, interaction: rcrd.Interaction, current: str) -> list[str]:
        return ["one", "two"]

    @song.prefix_command()
    async def secret(self, ctx: Context) -> None: ...

    @secret.check
    async def nobody(self, ctx: Context) -> bool:
        return False


Songs.__module__ = MODULE


def test_chosen_owners() -> None:
    async def main() -> None:
        async with connected(owner_id=USER, owner_ids=[ADMIN]) as (bot, api):
            for user_id, expected in ((USER, True), (ADMIN, True), (OWNER, False)):
                assert await bot.is_owner(user_id) is expected
            assert api.count("/applications/@me") == 0

    asyncio.run(main())


def test_fetched_owners() -> None:
    async def main() -> None:
        async with connected() as (bot, api):
            assert await bot.fetch_owner_ids() == {OWNER, ADMIN}
            assert not await bot.is_owner(READER)
            assert api.count("/applications/@me") == 1

    asyncio.run(main())


def test_autocomplete_of_a_module_that_is_off() -> None:
    def typing(bot: PikiBot, guild_id: int) -> rcrd.Interaction:
        option = {"name": "name", "type": 3, "value": "o", "focused": True}
        data = {
            "id": "7",
            "application_id": str(ME),
            "type": 4,
            "token": "abc",
            "version": 1,
            "guild_id": str(guild_id),
            "channel_id": "200",
            "user": user(USER),
            "entitlements": [],
            "data": {
                "id": "8",
                "name": "song",
                "type": 1,
                "options": [{"name": "play", "type": 1, "options": [option]}],
            },
        }
        return rcrd.Interaction.from_dict(data, bot.http)

    async def main() -> None:
        async with connected() as (bot, api):
            bot.add(Songs())
            bot.switches.attach(Source())
            for guild_id, expected in ((GUILD, []), (OTHER_GUILD, ["one", "two"])):
                assert await bot.commands.dispatch(typing(bot, guild_id))
                choices = api.requests[-1][1]["data"]["choices"]
                assert [choice["value"] for choice in choices] == expected

    asyncio.run(main())


def test_group_aliases() -> None:
    async def main() -> None:
        async with connected() as (bot, _):
            bundle = Songs()
            bot.add(bundle)
            assert bundle.song.aliases == ("songs",)
            for text, name in (
                ("songs play x", "song play"),
                ("SONG play x", "song play"),
                ("songs", "song"),
            ):
                command, _rest, _group = bot.commands._search_text(text, None)
                assert command is not None and command.qualified_name == name

    asyncio.run(main())


def test_help_uses_the_checks() -> None:
    async def main() -> None:
        async with connected() as (bot, _):
            bundle = Songs()
            bot.add(bundle)
            bot.switches.attach(Source())
            for guild_id, expected in ((GUILD, []), (OTHER_GUILD, ["play"])):
                help_command: Any = PikiHelpCommand()
                help_command.context = bot.get_context(message(bot, "!help", guild_id))
                found = await help_command.filter_commands([bundle.play, bundle.secret])
                assert [command.name for command in found] == expected

    asyncio.run(main())


def test_copied_messages_know_the_server_of_their_member() -> None:
    bot: Any = SimpleNamespace(http=rcrd.Http("token"))
    member = {
        "user": user(USER),
        "roles": [],
        "joined_at": "2026-01-01T00:00:00+00:00",
        "deaf": False,
        "mute": False,
        "flags": 0,
    }
    original = message(bot, "hi", GUILD)
    copied = copy_message(original, bot, member=member)
    assert copied.member is not None and copied.member.guild_id == GUILD
