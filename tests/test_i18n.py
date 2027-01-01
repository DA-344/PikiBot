"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import GUILD
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_switches import OTHER_GUILD, message

from PikiBot.API import (
    Context,
    Database,
    DatabaseEvent,
    LocalesInfo,
    PikiBot,
    Translator,
    describe_commands,
)

MAIN = '''
from PikiBot.API import Context, PikiBundle, group


class Radio(PikiBundle, name="Radio"):
    """Plays the radio."""

    def __init__(self):
        self.answers = []

    @group("radio", "Listen to the radio")
    async def radio(self, ctx: Context) -> None: ...

    @radio.duet(name="play")
    async def play(self, ctx: Context, station: str = "") -> None:
        """Play a station."""
        self.answers.append(await ctx.translate("Playing"))

    @radio.duet(name="stop", localization_domain="extra")
    async def stop(self, ctx: Context) -> None:
        """Stop it."""

    @radio.duet(name="list", localize=LOCALIZE)
    async def list_(self, ctx: Context) -> None:
        """Every station."""


async def setup(bot):
    bot.add(Radio())


async def teardown(bot):
    bot.remove(bot.bundles["Radio"])
'''
SPANISH = {
    "radio": "emisora",
    "play": "reproducir",
    "station": "cadena",
    "list": "lista",
    "Play a station.": "Reproduce una cadena.",
    "Playing": "Reproduciendo",
    "Ended": "Terminado",
}


def write(folder: Path, locale: str, texts: dict[str, str], name: str = "messages"):
    path = folder / locale / "LC_MESSAGES" / f"{name}.po"
    path.parent.mkdir(parents=True, exist_ok=True)
    header = 'msgid ""\nmsgstr "Content-Type: text/plain; charset=utf-8\\n"\n'
    entries = (
        f"\nmsgid {json.dumps(key)}\nmsgstr {json.dumps(value, ensure_ascii=False)}\n"
        for key, value in texts.items()
    )
    path.write_text(header + "".join(entries), encoding="utf-8")
    return path


class Plugin:
    """A plugin in a temporary folder."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def write(self, locales: Any, *, localize: bool | None = None) -> None:
        info = {
            "name": "Radio",
            "version": "1.0",
            "entrypoint": {"module": "main", "setup": "setup", "teardown": "teardown"},
            "author": "me",
        }
        if locales is not None:
            info["locales"] = locales
        self.path.mkdir(exist_ok=True)
        (self.path / "extension.yml").write_text(json.dumps(info), encoding="utf-8")
        code = MAIN.replace("LOCALIZE", repr(localize))
        (self.path / "main.py").write_text(code, encoding="utf-8")


@pytest.fixture
def plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Plugin]:
    import PikiBot.Plugins as plugins

    monkeypatch.setattr(PikiBot, "DEFAULT_PLUGINS_PATH", tmp_path)
    monkeypatch.setattr(plugins, "__path__", [str(tmp_path)])
    found = Plugin(tmp_path / "I18nRadio")
    found.write("texts")
    write(found.path / "texts", "es", SPANISH)
    write(found.path / "texts", "es", {"stop": "parar"}, "extra")
    yield found


def make(**options: Any) -> PikiBot:
    bot = PikiBot(
        prefix="!",
        intents=rcrd.default_intents(),
        create_db_tables=False,
        **options,
    )
    gateway: Any = SimpleNamespace(
        http=rcrd.Http("token"), cache=None, authenticated_user=None
    )
    bot._gateway = gateway
    return bot


def localize(bot: PikiBot) -> dict[str, Any]:
    """What ``sync`` does before sending the commands."""
    found = {}
    for node in bot.commands.walk():
        if bot.commands.translator is not None:
            bot.commands.translator.localize(node)
        found[node.qualified_name] = node
    return found


class Source:
    """The dashboard, without a database."""

    def __init__(self) -> None:
        self.languages: dict[int, str] = {GUILD: "es"}
        self.reads: list[int] = []
        self.broken = False

    async def language(self, guild_id: int) -> str | None:
        self.reads.append(guild_id)
        if self.broken:
            raise OSError
        return self.languages.get(guild_id)


# -- catalogs


def test_matching_locales(tmp_path: Path) -> None:
    write(tmp_path, "es", {"a": "es a", "b": "es b"})
    write(tmp_path, "es-419", {"a": "419 a"})
    write(tmp_path, "pt_BR", {"a": "br a"})
    write(tmp_path, "en", {"c": "en c"})
    found = Translator(path=tmp_path, default_locale="en")
    for locale, expected in {
        "es-ES": ["es a", "es b", "en c"],
        "es-419": ["419 a", "es b", "en c"],
        "pt-BR": ["br a", "b", "en c"],
        "pt-PT": ["br a", "b", "en c"],
        "ja": ["a", "b", "en c"],
    }.items():
        assert [found.translate_sync(key, locale) for key in "abc"] == expected
    assert found.translate_sync("", "es") == ""


def test_compiled_catalogs(tmp_path: Path) -> None:
    import os

    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    source = write(tmp_path, "es", {"a": "old"})
    compiled = source.with_suffix(".mo")
    with source.open("rb") as po, compiled.open("wb") as mo:
        write_mo(mo, read_po(po))
    found = Translator(path=tmp_path, default_locale="en")
    assert found.translate_sync("a", "es") == "old"

    write(tmp_path, "es", {"a": "new"})
    os.utime(compiled, (1, 1))
    assert found.translate_sync("a", "es") == "old"  # it is in memory
    found.reload()
    assert found.translate_sync("a", "es") == "new"

    source.unlink()  # only the compiled one is distributed
    found.reload()
    assert found.translate_sync("a", "es") == "old"


def test_a_wrong_catalog_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path, "es", {"a": "b"}).write_bytes(b'msgid "a"\nmsgstr "\xff"')
    found = Translator(path=tmp_path, default_locale="en")
    assert found.translate_sync("a", "es") == "a"
    assert "Could not read the translations" in caplog.text


# -- extension.yml


def test_locales_of_the_manifest() -> None:
    assert LocalesInfo.from_raw(None) is None
    assert LocalesInfo.from_raw("lang/po") == LocalesInfo(path="lang/po")
    assert LocalesInfo.from_raw({"catalog": "radio", "commands": False}) == LocalesInfo(
        path="locales", catalog="radio", commands=False
    )
    for bad in (
        "",
        "../x",
        "/x",
        {"path": "C:/x"},
        {"catalog": "a/b"},
        {"catalog": ""},
    ):
        with pytest.raises(ValueError):
            LocalesInfo.from_raw(bad)
    with pytest.raises(ValueError, match="comands"):
        LocalesInfo.from_raw({"comands": True})
    wrong: Any
    for wrong in (["x"], {"commands": "no"}):
        with pytest.raises(TypeError):
            LocalesInfo.from_raw(wrong)  # ty: ignore[invalid-argument-type]


def test_commands_use_their_extension(plugin: Plugin) -> None:
    async def main() -> None:
        bot = make()

        @bot.prefix_command()
        async def play(ctx: Context) -> None: ...

        own_locales = bot.available_locales  # the ones of the help command
        assert own_locales[0] == "en" and "es" in own_locales
        write(plugin.path / "texts", "pl", {"Ended": "Koniec"})
        await bot.load_extension(plugin.path)
        try:
            assert bot.available_locales == ("en", *sorted({*own_locales[1:], "pl"}))
            assert describe_commands(bot)["languages"] == [*bot.available_locales]

            nodes = localize(bot)
            both = {"es-ES": "reproducir", "es-419": "reproducir"}
            assert nodes["radio play"].name_localizations == both
            assert nodes["radio play"].description_localizations["es-ES"] == (
                "Reproduce una cadena."
            )
            option = nodes["radio play"].parameters["station"]
            assert option.settings.name_localizations["es-ES"] == "cadena"
            assert nodes["radio"].name_localizations["es-ES"] == "emisora"
            # It has its own catalog.
            assert nodes["radio stop"].name_localizations["es-ES"] == "parar"

            # The command of the host has the same name, but not the translations of the plugin.
            own: Any = next(n for n in bot.commands.prefix_commands if n.name == "play")
            assert own.get_translator(bot) is None
        finally:
            await bot.unload_extension("Radio")
        assert bot.available_locales == own_locales
        assert make(use_i18n=False).available_locales == ("en",)

    asyncio.run(main())


def test_an_extension_can_keep_its_commands(plugin: Plugin) -> None:
    async def main() -> None:
        plugin.write({"path": "texts", "commands": False}, localize=True)
        bot = make()
        await bot.load_extension(plugin.path)
        try:
            nodes = localize(bot)
            assert not nodes["radio play"].name_localizations
            assert nodes["radio list"].name_localizations["es-ES"] == "lista"
            # Its texts are still translated.
            found = await bot.translate(
                "Ended", "PikiBot.Plugins.I18nRadio.main", locale="es"
            )
            assert found == "Terminado"
        finally:
            await bot.unload_extension("Radio")

    asyncio.run(main())


def test_catalog_of_the_extension_and_reloading(plugin: Plugin) -> None:
    async def main() -> None:
        bot = make()
        await bot.load_extension(plugin.path)
        try:
            assert localize(bot)["radio play"].name_localizations
            plugin.write({"path": "texts", "catalog": "extra"})
            await bot.reload_extension("Radio")
            nodes = localize(bot)
            assert not nodes["radio play"].name_localizations
            assert nodes["radio stop"].name_localizations["es-ES"] == "parar"

            write(plugin.path / "texts", "es", {"stop": "detener"}, "extra")
            await bot.reload_extension("Radio")
            assert localize(bot)["radio stop"].name_localizations["es-ES"] == "detener"
        finally:
            await bot.unload_extension("Radio")

    asyncio.run(main())


def test_missing_folder_and_disabled(
    plugin: Plugin, caplog: pytest.LogCaptureFixture
) -> None:
    async def main() -> None:
        for bot, locales in ((make(), "nothing"), (make(use_i18n=False), "texts")):
            plugin.write(locales)
            await bot.load_extension(plugin.path)
            try:
                assert not localize(bot)["radio play"].name_localizations
                assert (
                    await bot.translate("Ended", "Plugins.I18nRadio", locale="es")
                    == "Ended"
                )
            finally:
                await bot.unload_extension("Radio")

    asyncio.run(main())
    assert caplog.text.count("The translations of extension 'Radio' are not in") == 1


def test_extensions_without_locales_use_the_ones_of_the_bot(
    plugin: Plugin, tmp_path: Path
) -> None:
    async def main() -> None:
        write(tmp_path / "global", "es", {"play": "tocar"})
        bot = make(locales_path=tmp_path / "global")
        for locales, expected in ((None, "tocar"), ("texts", "reproducir")):
            plugin.write(locales)
            await bot.load_extension(plugin.path)
            try:
                names = localize(bot)["radio play"].name_localizations
                assert names["es-ES"] == expected
            finally:
                await bot.unload_extension("Radio")

    asyncio.run(main())


# -- the language of each server


def test_answers_use_the_language_of_the_server(
    plugin: Plugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Database, "is_initialized", lambda: True)

    async def main() -> None:
        bot, source = make(), Source()
        await bot.load_extension(plugin.path)
        bot.languages.attach(source)
        try:
            bundle: Any = bot.bundles["Radio"]

            async def use(content: str, guild_id: int | None) -> list[str]:
                bundle.answers.clear()
                await bot._run_text(message(bot, content, guild_id))
                return list(bundle.answers)

            assert await use("!radio play", GUILD) == ["Reproduciendo"]
            assert await use("!emisora reproducir", GUILD) == ["Reproduciendo"]
            assert await use("!radio play", OTHER_GUILD) == ["Playing"]
            with pytest.raises(rcrd.commands.UnknownCommand):
                await use("!emisora reproducir", OTHER_GUILD)
            assert await use("!radio play", None) == ["Playing"]
            assert source.reads == [GUILD, OTHER_GUILD]  # once for each server

            source.languages = {OTHER_GUILD: "es"}
            Database.events._dispatch(DatabaseEvent("settings", None))
            assert await use("!radio play", GUILD) == ["Playing"]
            assert await use("!radio play", OTHER_GUILD) == ["Reproduciendo"]
            module = type(bundle).__module__
            assert await bot.translate("Ended", module, guild_id=OTHER_GUILD) == (
                "Terminado"
            )

            # If the database stops working, the last one is still used.
            source.broken = True
            Database.events._dispatch(DatabaseEvent("settings", None))
            for _ in range(2):
                assert await use("!radio play", OTHER_GUILD) == ["Reproduciendo"]
            assert len(source.reads) == 5
        finally:
            bot.languages.attach(None)
            await bot.unload_extension("Radio")

    asyncio.run(main())


def test_the_language_of_discord_is_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Database, "is_initialized", lambda: True)

    async def main() -> None:
        bot, source = make(), Source()
        guilds = {
            GUILD: SimpleNamespace(preferred_locale="fr"),
            OTHER_GUILD: SimpleNamespace(preferred_locale="fr"),
        }
        bot._gateway.cache = SimpleNamespace(guild=guilds.get)
        bot.languages.attach(source)
        try:
            resolve = bot.languages.resolve
            assert [await resolve(i) for i in (GUILD, OTHER_GUILD, 5, None)] == [
                "es",
                "fr",
                "en",
                "en",
            ]

            def locale(guild_id: int | None, **values: Any) -> str:
                interaction: Any = SimpleNamespace(guild_id=guild_id, **values)
                ctx = bot.get_context(message(bot, "x", guild_id))
                ctx.interaction, ctx.message = interaction, None
                return ctx.locale

            assert locale(GUILD, guild_locale="fr", locale="de") == "es"
            assert locale(OTHER_GUILD, guild_locale="fr", locale="de") == "fr"
            assert locale(None, guild_locale=None, locale="de") == "de"
        finally:
            bot.languages.attach(None)

    asyncio.run(main())


# -- with a database


def test_the_dashboard_stores_it(database_url: str) -> None:
    async def sql(query: str) -> Any:
        async with Database.acquire() as session:
            return await session.execute(text(query))

    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        Database.events.start(database_url)
        bot = make()
        try:
            await sql("DELETE FROM dashboard_settings")
            await bot.load_extension(bot.DEFAULT_MODULES_PATH / "Dashboard")
            assert await bot.languages.resolve(GUILD) == "en"
            for query, language, prefix in (
                (
                    f"INSERT INTO dashboard_settings (guild_id, language) VALUES ({GUILD}, 'es')",
                    "es",
                    "!",
                ),
                ("UPDATE dashboard_settings SET prefix = '?'", "es", "?"),
                ("UPDATE dashboard_settings SET language = NULL", "en", "?"),
            ):
                await sql(query)
                async with asyncio.timeout(3):  # the event of the trigger arrives
                    while (
                        await bot.languages.resolve(GUILD),
                        await bot.prefixes.shown(GUILD),
                    ) != (language, prefix):
                        await asyncio.sleep(0.02)
        finally:
            await bot.unload_extension("Dashboard")
            await Database.close()

    asyncio.run(main())
