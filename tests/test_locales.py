"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The translations of the bot and of every module. A new module, or a new language, is tested without doing anything.
from __future__ import annotations

import ast
import asyncio
import functools
import importlib
import random
import re
import runpy
import string
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any

import pytest
import rcrd
import yaml
from babel.messages.pofile import read_po
from fake_discord import USER
from rcrd import commands
from rcrd.commands.hooks import handle_error
from rcrd.commands.options import check_name
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_i18n import localize, make, write
from test_prefixes import _help
from test_switches import message

from PikiBot.API import Context, Database, PikiBot, Texts, explain_error, group
from PikiBot.Core.help import (
    PikiCollapsibleHelpCommand,
    PikiDefaultHelpCommand,
    PikiMinimalHelpCommand,
)
from PikiBot.Core.switches import ModuleDisabled

MODULES = PikiBot.DEFAULT_MODULES_PATH
CORE = MODULES.parent / "Core"
CATALOGS = sorted(
    path
    for folder in (CORE, *MODULES.iterdir())
    for path in folder.glob("locales/*/LC_MESSAGES/*.po")
)
COMMAND = re.compile(r"(?<!`)`/?([^\W\d_][\w ]*)`(?!`)")
EXAMPLE = re.compile(r"(?<!`)``([^`]+)``(?!`)")
"""A command with the values of its options."""
SCRIPT: dict[str, Callable[..., Any]] = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/i18n/extract.py")
)


def read(path: Path) -> dict[str, str]:
    with path.open("rb") as file:
        return {
            str(item.id): str(item.string)
            for item in read_po(file, abort_invalid=True)
            if item.id
        }


def fields(text: str) -> set[tuple[str | None, ...]]:
    """The placeholders of a text, with how they are formatted."""
    return {part[1:] for part in string.Formatter().parse(text) if part[1] is not None}


@pytest.fixture(scope="module")
def process() -> Iterator[ProcessPoolExecutor]:
    """Another process, because unloading a module breaks the tests that have imported it."""
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        yield pool


@pytest.mark.parametrize("path", CATALOGS, ids=lambda path: path.parts[-5:-2:2])
def test_catalogs(path: Path, process: ProcessPoolExecutor) -> None:
    process.submit(_check_catalog, path).result(60)


def _check_catalog(path: Path) -> None:
    module, locale = path.parents[3], path.parents[1].name
    template, _, _ = asyncio.run(SCRIPT["extract"](module))
    texts = read(path)
    wanted = {str(item.id) for item in template if item.id}
    assert set(texts) == wanted, "Run `make i18n-extract`"
    assert [key for key, value in texts.items() if not value] == []
    if module != CORE:
        info = yaml.safe_load((module / "extension.yml").read_text("utf-8"))
        # It is the description of an item of the help.
        assert len(texts[info["description"]]) <= 100
    for key, value in texts.items():
        # Texts such as "\n**Points:** {points}" are joined to others.
        edges = [re.findall(r"^\s*|\s*$", text_) for text_ in (key, value)]
        assert edges[0] == edges[1], key
        if key in texts and "{" in key and "```json" not in key:
            assert fields(key) == fields(value), key

    async def main() -> None:
        bot = SCRIPT["offline_bot"]()
        if module != CORE:
            await bot.load_extension(module)
        try:
            nodes = localize(bot)
            names = {name.split()[0] for name in nodes}
            paths = {}
            for name, node in nodes.items():
                chain = (*reversed(node.parents), node)
                paths[name] = " ".join(
                    texts.get(item.name, item.name) for item in chain
                )
            # The commands that the texts mention exist, and are the translated ones in translations.
            for key, value in texts.items():
                found = [
                    item for item in COMMAND.findall(key) if item.split()[0] in names
                ]
                assert set(found) <= set(nodes), key
                shown = COMMAND.findall(value)
                assert {paths[item] for item in found} <= set(shown), value
                written = EXAMPLE.findall(value)
                for example in EXAMPLE.findall(key):
                    path = max(
                        (
                            name
                            for name in nodes
                            if f"{example} ".startswith(f"{name} ")
                        ),
                        key=len,
                    )
                    wanted = paths[path] + example.removeprefix(path)
                    assert wanted in written, value
        finally:
            if module != CORE:
                await bot.unload_extension(module.name)

    asyncio.run(main())
    assert locale.split("-")[0].isalpha()


def _size(data: dict[str, Any]) -> int:
    """How Discord counts a command: the longest translation of each name and description."""
    total = 0
    for field in ("name", "description"):
        translations = data.get(f"{field}_localizations") or {}
        total += max(map(len, (data.get(field) or "", *translations.values())))
    if "value" in data:
        total += len(str(data["value"]))
    return total + sum(
        _size(item) for key in ("options", "choices") for item in data.get(key) or ()
    )


def _check(data: dict[str, Any]) -> None:
    options = data.get("options") or []
    assert len(options) <= 25
    for locale in {
        key for item in options for key in item.get("name_localizations") or ()
    }:
        names = [
            (item.get("name_localizations") or {}).get(locale, item["name"])
            for item in options
        ]
        assert len(names) == len(set(names)), (data["name"], locale, names)
    for item in options:
        _check(item)


@pytest.mark.parametrize(
    "module", sorted(path.parent.name for path in MODULES.glob("*/extension.yml"))
)
def test_commands_fit_in_discord(module: str, process: ProcessPoolExecutor) -> None:
    process.submit(_check_commands, module).result(60)


def _check_commands(module: str) -> None:
    async def main() -> None:
        bot = SCRIPT["offline_bot"]()
        await bot.load_extension(MODULES / module)
        try:
            localize(bot)
            locales = (MODULES / module / "locales").glob("*/LC_MESSAGES/messages.po")
            for texts in map(read, locales):
                for node in bot.commands.walk():
                    if isinstance(node, commands.ContextMenu):
                        continue
                    check_name(texts.get(node.name, node.name))
                    assert len(texts.get(getattr(node, "description", ""), "")) <= 100
                    for option in getattr(node, "parameters", {}).values():
                        check_name(texts.get(option.name, option.name))
                        assert len(texts.get(option.description, "")) <= 100
            for node in bot.commands:
                if not isinstance(node, commands.PrefixCommand):
                    data = node.to_dict()
                    _check(data)
                    assert _size(data) <= 8000, node.name
        finally:
            await bot.unload_extension(module)

    asyncio.run(main())


# -- the help command


class Marked:
    """Instead of every translation, what had to be translated between « and »."""

    def translate_sync(
        self, message: str, locale: str, *, domain: str | None = None
    ) -> str:
        # The help does not repeat the first paragraph if it is the description.
        return "\n\n".join(f"«{part}»" for part in message.split("\n\n") if part)

    async def translate(
        self, message: str, locale: str, *, domain: str | None = None
    ) -> str:
        return self.translate_sync(message, locale)


async def _use_help(
    locale: str, command: Any, *, marked: bool = False, permissions: int = 8
) -> dict[str, str]:
    """Everything that a help command answers, by what was asked."""
    asked = (
        *(
            "",
            "economy",
            "giveaways",
            "nothing at all",
            "company jab",
            "help",
            "Economy",
        ),
        *("eco", "company", "company job take", "gov admin mint", "giveaway start"),
        *("eco balance nothing", "eco nothing", "compani", "ping", "manage"),
    )
    bot = make(
        default_locale=locale, help_command=command, dashboard_url="https://example.com"
    )

    @bot.prefix_command(aliases=["pong"])
    async def ping(ctx: Context, value: str) -> None: ...

    @bot.prefix_command(
        default_member_permissions=rcrd.Permissions.MANAGE_GUILD,
        description="«Manage»",
    )
    async def manage(ctx: Context) -> None: ...

    @bot.context_menu("Ping")
    async def menu(ctx: Context, user: rcrd.User) -> None: ...

    for name in ("Economy", "Giveaways"):
        await bot.load_extension(MODULES / name)
    if marked:
        translators: Any = [bot, *bot.extensions]
        translators[0]._core_translator = Marked()
        for extension in translators[1:]:
            extension.translator = Marked()
    found = {}
    for text_ in asked:
        sent = await _help(bot, f"!help {text_}".strip(), permissions)
        parts = [part.to_dict() for one in sent for part in one.get("components", ())]
        found[text_] = "\n".join(
            [*(one.get("content", "") for one in sent), *_texts(parts)]
        )
    return found


def _check_help(locale: str, folder: Path) -> None:
    texts = read(CORE / "locales" / locale / "LC_MESSAGES/messages.po")

    async def main() -> None:
        shown = await _use_help(locale, PikiCollapsibleHelpCommand())
        assert all(shown.values())
        everything = "\n".join(shown.values())
        for name in ("Economy", "Giveaways"):
            own = read(MODULES / name / "locales" / locale / "LC_MESSAGES/messages.po")
            info = yaml.safe_load((MODULES / name / "extension.yml").read_text("utf-8"))
            # The module is found by its name in the code, and shown with the translated one.
            title = f"## {own[name]}\n{own[info['description']]}"
            assert title in shown[name.lower()]
            assert own[name] in shown[""] and info["description"] not in everything
            if name == "Economy":
                path = " ".join(own[word] for word in ("company", "job", "take"))
                assert f"`!{path} <{own['job_id']}>`" in shown["company job take"]
                assert f"`!{path}" in shown["company"]
        assert (
            texts["There is nothing called “{name}”."].format(name="nothing")
            in (shown["nothing at all"])
        )
        assert texts["Open a module to see its commands."] in shown[""]
        english = [
            key
            for key, value in texts.items()
            if key != value and " " in key.strip() and not fields(key)
        ]
        assert [key for key in english if key in everything] == []

        # The translations of whoever hosts the bot go first, and include its own texts.
        write(folder, locale, {"Our commands": "¡Nuestros!", "Options": "¡Opciones!"})
        bot = make(default_locale=locale, locales_path=folder)
        with bot.use_locale(locale):
            tr = Texts("PikiBot.Core.help")
            assert tr("Options") == "¡Opciones!" and tr("Our commands") == "¡Nuestros!"
            assert tr("Help") == texts["Help"] and tr("Mine") == "Mine"

    asyncio.run(main())


@pytest.mark.parametrize(
    "locale", sorted(path.name for path in (CORE / "locales").iterdir())
)
def test_help(locale: str, tmp_path: Path, process: ProcessPoolExecutor) -> None:
    process.submit(_check_help, locale, tmp_path).result(60)


def _check_marked_help() -> None:
    async def main() -> None:
        for command in (
            PikiCollapsibleHelpCommand(),
            PikiDefaultHelpCommand(show_parameter_descriptions=True),
            PikiMinimalHelpCommand(),
        ):
            shown = await _use_help("es", command, marked=True)
            assert all(shown.values())
            if isinstance(command, PikiCollapsibleHelpCommand):
                denied = await _use_help("es", command, marked=True, permissions=0)
                shown["manage"] = denied["manage"]
                assert "«You cannot use" in shown["manage"]
            for asked, text_ in shown.items():
                left = text_
                while left != (left := re.sub(r"«[^«»]*»", "", left)):
                    pass
                # The descriptions that do not fit are cut.
                left = re.sub(r"«[^«»\n]*(…|\.\.\.)", "", left)
                # What was asked, the aliases and the default values are not translated.
                left = re.sub(r"`[^`]*`|</[^>]*>", "", left)
                for word in (
                    *asked.split(),
                    "economy",
                    "ge",
                    "None",
                    "ping",
                    "Ping",
                    "pong",
                    "manage",
                    "value",
                ):
                    left = re.sub(rf"\b{word}\b", "", left)
                assert re.findall(r"[^\W\d_]{2,}", left) == [], (asked, left)

    asyncio.run(main())


def test_everything_in_the_help_is_translated(process: ProcessPoolExecutor) -> None:
    process.submit(_check_marked_help).result(60)


def _check_slash_help() -> None:
    async def main() -> None:
        bot = make(default_locale="en")
        for name in ("Economy", "Giveaways"):
            await bot.load_extension(MODULES / name)
        names = localize(bot)["help"].name_localizations
        assert names["es-ES"] == "ayuda" and names["de"] == "hilfe"
        command: Any = bot.help_command
        interaction = SimpleNamespace(locale="es-ES", guild_id=1, guild_locale="de")
        ctx: Any = SimpleNamespace(
            client=bot,
            interaction=interaction,
            message=None,
            guild_id=1,
            locale="de",
            member=SimpleNamespace(permissions=rcrd.Permissions.ADMINISTRATOR),
        )
        helper = command.copy()
        helper.context = ctx
        helper._can_run = _yes
        # The names are suggested in the language of the user, and can be searched in both.
        with bot.use_locale("es"):
            for text_ in ("economí", "econom", "Economy"):
                assert "Economía" in await helper.get_suggestions(text_)
            assert "empresa" in await helper.get_suggestions("compan")
            assert helper.find_extension("economía") is helper.find_extension("Economy")
            assert helper.command_not_found("empresaa").startswith(
                "No hay nada llamado “empresaa”. ¿Querías decir `empresa`"
            )
            assert "¿Querías decir `empresa`" in helper.command_not_found("compani")

            @group("radio", "The radio")
            async def radio(ctx: Context) -> None: ...

            own: Any = [radio.callback_command]
            assert helper._localized_qualified_name(own[0]) == "radio"
            several = helper.command_not_found("crear")
            assert several.count("crear`") > 1 and "` o `" in several
            assert helper._summarize((radio, own), describe=False).endswith("\n-# solo")

        sent: list[str] = []

        async def send(content: str) -> None:
            sent.append(content)

        async def nothing(*_: Any, **__: Any) -> None: ...

        helper.send, helper.prepare_help_command = send, nothing
        await helper.command_callback(ctx, command="nothing")
        assert sent == ["No hay nada llamado “nothing”."]  # not in German

    asyncio.run(main())


async def _yes(*_: Any) -> bool:
    return True


def test_slash_help_uses_the_language_of_the_user(process: ProcessPoolExecutor) -> None:
    process.submit(_check_slash_help).result(60)


def test_disabled_modules_are_told_in_the_language_of_the_server() -> None:
    bot = make()
    with bot.use_locale("es"):
        error = ModuleDisabled("Music")
        assert explain_error(error).startswith("El módulo Music está apagado")
        # Logs are not translated.
        assert str(error).startswith("Music is turned off in this server.")


def test_texts(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        bot, tr = make(), Texts("anything")
        found = {"Hi {name}": "Hola {name}", "Bye {name}": "Adiós {nombre}"}
        translator: Any = SimpleNamespace(
            translate_sync=lambda text, locale, domain: (
                found.get(text, text) if locale == "es" else text
            )
        )
        bot._translator = translator
        assert tr("Hi {name}", name="Ana") == "Hi Ana"  # nothing is being answered
        with bot.use_locale("es"):
            assert tr("Hi {name}", name="Ana") == "Hola Ana"
            assert tr("Hi {name}") == "Hola {name}"
            assert tr("Bye {name}", name="Ana") == "Bye Ana"  # a wrong translation
            # Other tasks have their own language.
            assert await asyncio.create_task(_say(bot, tr)) == "Hi Ana"
            assert tr("Hi {name}", name="Ana") == "Hola Ana"
            with pytest.raises(KeyError):
                tr("No {value}", name="Ana")
        assert tr("Hi {name}", name="Ana") == "Hi Ana"

    asyncio.run(main())
    assert "wrong placeholders" in caplog.text


async def _say(bot: PikiBot, tr: Texts) -> str:
    with bot.use_locale("en"):
        await asyncio.sleep(0)
        return tr("Hi {name}", name="Ana")


def test_interactions_have_a_language(monkeypatch: pytest.MonkeyPatch) -> None:
    class Interaction(SimpleNamespace):
        pass

    monkeypatch.setattr(rcrd, "Interaction", Interaction)

    async def main() -> None:
        bot, seen = make(), []
        translator: Any = SimpleNamespace(
            translate_sync=lambda text, locale, domain: locale
        )
        bot._translator = translator

        async def handler(_: Any) -> None:
            seen.append(Texts("anything")("Hi"))

        async def use(guild_locale: str | None, locale: str | None) -> None:
            payload = Interaction()
            payload.guild_id, payload.guild_locale = 1, guild_locale
            payload.locale = locale
            await bot._run_handler("button", handler, payload)

        await use("fr", "es-ES")
        await use(None, "es-ES")  # direct messages
        await use(None, None)
        monkeypatch.setattr(bot.languages, "chosen", lambda _: "de")  # in the dashboard
        await use("fr", "es-ES")
        assert seen == ["fr", "es-ES", "en", "de"]

    asyncio.run(main())


def _texts(value: Any) -> list[str]:
    """Everything that can be read in the components of a message."""
    if isinstance(value, dict):
        keys = ("content", "label", "title", "description", "placeholder")
        own = [value[key] for key in keys if isinstance(value.get(key), str)]
        return own + [text for item in value.values() for text in _texts(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _texts(item)]
    return []


ECONOMY = MODULES / "Economy"


@pytest.mark.parametrize(
    "locale", sorted(path.name for path in (ECONOMY / "locales").iterdir())
)
def test_economy(
    locale: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts = read(ECONOMY / "locales" / locale / "LC_MESSAGES/messages.po")
    sent: list[str] = []
    guild = random.randrange(10**17, 10**18)
    code = "".join(random.choices(string.ascii_uppercase, k=5))

    async def respond(_: Any, content: str = "", **options: Any) -> None:
        parts = options.get("components") or ()
        sent.extend([content, *_texts([part.to_dict() for part in parts])])

    async def owner(*_: Any) -> bool:
        return True

    async def main() -> None:
        await Database.connect(create_async_engine(database_url), create_tables=False)
        bot = make(default_locale=locale)
        monkeypatch.setattr(Context, "respond", respond)
        monkeypatch.setattr(PikiBot, "is_owner", owner)
        monkeypatch.setattr(
            Context,
            "member",
            property(
                lambda _: SimpleNamespace(permissions=rcrd.Permissions.ADMINISTRATOR)
            ),
        )
        await bot.load_extension(ECONOMY)
        paths = sorted(localize(bot), key=len, reverse=True)

        async def use(*lines: str) -> str:
            sent.clear()
            for line in lines:
                # It is written with the names of the commands in that language.
                path = next(path for path in paths if f"{line} ".startswith(f"{path} "))
                name = " ".join(texts[word] for word in path.split())
                content = f"!{name}{line.removeprefix(path)}"
                await bot._run_text(message(bot, content, guild))
            return "\n".join(sent)

        def start(text: str) -> str:
            """The first words of a translation, before the values."""
            return texts[text].split("{")[0].split("`")[0]

        try:
            bundle: Any = bot.bundles["Economy"]
            async with asyncio.timeout(20):  # the goods and the rules are saved
                while True:
                    async with Database.acquire() as session:
                        rules = importlib.import_module(
                            type(bundle).__module__.replace(
                                "bundles.citizen", "core.models"
                            )
                        ).RuleDef
                        if (await session.execute(rules.__table__.select())).first():
                            break
                    await asyncio.sleep(0.05)
            missing = next(text for text in texts if "has no economy yet" in text)
            assert start(missing) in await use("eco balance")
            ready = await use(f'gov admin found "Tierra {code}" {code} $')
            assert f"Tierra {code}" in ready and texts["Open menu"] in ready
            welcome = next(text for text in texts if "Welcome to **{country}**" in text)
            assert start(welcome) in await use("eco join")
            # The names in the code can also be written.
            sent.clear()
            await bot._run_text(message(bot, "!eco balance", guild))
            balance = next(text for text in texts if "Your balance in" in text)
            assert texts[balance].split("\n-# ")[1].split("{")[0] in "\n".join(sent)
            async with Database.acquire() as session:
                await session.execute(
                    text(
                        "UPDATE eco_country c SET representative_citizen_id = z.id FROM eco_citizen z"
                        " WHERE z.country_id = c.id AND z.discord_id = :user AND c.guild_id = :guild"
                    ),
                    {"user": USER, "guild": guild},
                )
            shown = [
                await use("gov admin government appointed"),
                await use("company create Panaderia agriculture"),
                await use("company create Panaderia agriculture"),  # it already exists
                await use("gov admin mint 50", "eco history", "eco guide", "eco menu"),
                await use("eco market", "eco market goods", "eco market prices"),
                await use("eco market stock", "eco trade", "eco rate"),
                await use("eco bank", "eco bank loans", "eco bank loan 5 2"),
                await use("eco stats", "eco ranking", "eco info"),
                await use("company", "company all", "company recipes"),
                await use("company job", "company job list"),
                await use("company job work", "company job take 0"),
                await use("gov", "gov decrees", "gov decrees logs"),
                await use("gov decrees set labor.max_shifts_per_cycle 4"),
                await use("gov decrees set labor.max_shifts_per_cycle 400"),
                await use(f"gov decrees set trade.enabled {texts['no']}"),
                await use(f"gov decrees set trade.enabled {texts['yes']}"),
                await use("gov elections", "gov elections start", "gov proposals"),
                await use(
                    f"gov proposals decree trade.enabled {texts['no']}", "gov proposals"
                ),
                await use("gov sectors", "gov sectors unlock mining", "gov projects"),
                await use("gov policies", "gov policies scopes", "gov policies wizard"),
                await use("gov policies template vat", "gov policies"),
                await use("gov policies add x transaction 0 {}"),
                await use(
                    "gov admin audit", "gov admin diagnostics", "gov admin flags"
                ),
            ]
            panels = importlib.import_module(
                type(bundle).__module__.replace("citizen", "panels")
            )
            forms: list[str] = []

            async def send_modal(_: str, title: str, fields: list[Any]) -> None:
                forms.extend([title, *_texts([field.to_dict() for field in fields])])
                for field in (found.to_dict() for found in fields):
                    assert len(field.get("label") or "") <= 45, field
                    assert len(field.get("description") or "") <= 100, field

            async with Database.acquire() as session:
                query = "SELECT max(id) FROM eco_company"
                company = (await session.execute(text(query))).scalar_one()
            shown += [
                await use(f"company produce {company} grow_wheat 1"),
                await use(f"company produce {company} grow_wheat 1"),  # no capacity
                await use(f"company produce {company} mine_coal 1"),  # another sector
                await use(f"eco market sell wheat 3 2.50 {company} true"),
                await use(f"company job post {company} Panadero 5 1 4 2"),
                await use("company job list", "company job", "eco market"),
                await use(f"company shares {company}"),
                await use(f"company dividend {company} 5"),  # without money
                await use(f"company fund {company} 5"),  # it is not public
                await use(f"gov sectors license {company} agriculture"),
            ]
            assert f"10 × {texts['Wheat']}" in "\n".join(shown)
            button: Any = SimpleNamespace(
                guild_id=guild,
                author=SimpleNamespace(id=USER),
                member=SimpleNamespace(permissions=rcrd.Permissions.ADMINISTRATOR),
                send_modal=send_modal,
            )
            main: Any = importlib.import_module(
                type(bundle).__module__.replace("bundles.citizen", "main")
            )
            menu = main._bundles[-1]
            with bot.use_locale(locale):
                for form in ("found", "appoint", "pay", "sell", "create"):
                    await getattr(menu, f"{form}_form")(button, USER)
                for form in ("sell", "produce", "hire"):
                    await getattr(menu, f"{form}_form")(button, USER, str(company))
                for form in ("deposit", "withdraw", "dividend"):
                    await menu.money_form(button, USER, form, str(company))
                for rule in ("trade.enabled", "market.listing_fee_rate"):
                    await menu.rule_form(button, USER, rule)
            shown += forms
            ctx: Any = bot.get_context(message(bot, "", guild))
            with bot.use_locale(locale):
                for page in (
                    *("home", "jobs", "openings", "companies.all", "rules"),
                    *("country", "votes", "market", "imports", "history"),
                    f"company.{company}",
                ):
                    parts = await panels.render(bundle.eco, ctx, page, None)
                    shown.append("\n".join(_texts([part.to_dict() for part in parts])))
            assert all(shown)
            everything = "\n".join(shown)
            assert "Panaderia" in everything and texts["Wheat"] in everything

            english = [
                key
                for key, value in texts.items()
                if key != value and len(key) > 7 and not fields(key) and " " in key
            ]
            assert [key for key in english if key in everything] == []
            failed = next(text for text in texts if "error has been logged" in text)
            assert texts[failed] not in everything
        finally:
            await bot.unload_extension("Economy")
            await Database.close()

    asyncio.run(main())


# -- the errors of rcrd


def _raised_by_rcrd() -> Iterator[tuple[str, str]]:
    """The class and the message of every error that rcrd explains to users."""
    for path in Path(commands.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
                continue
            kind, call = getattr(node.exc.func, "id", ""), node.exc
            found = getattr(commands, kind, None)
            if not isinstance(found, type) or not issubclass(
                found, commands.UsageError
            ):
                continue
            if kind == "MissingPermissions":  # it writes its own message
                yield (
                    kind,
                    str(commands.MissingPermissions(rcrd.Permissions.BAN_MEMBERS)),
                )
                continue
            texts = [""]
            message: Any = call.args[0]
            for part in getattr(message, "values", [message]):
                if isinstance(part, ast.Constant):
                    options = [str(part.value)]
                elif isinstance(part.value, ast.IfExp):
                    options = [part.value.body.value, part.value.orelse.value]
                else:
                    options = ["value"]
                texts = [before + after for before in texts for after in options]
            for text_ in texts:
                yield kind, text_


def test_every_error_of_rcrd_is_known() -> None:
    bot, option = make(), SimpleNamespace(name="value")
    translator: Any = Marked()
    bot._core_translator = translator
    raised = list(_raised_by_rcrd())
    assert len(raised) >= 17
    for kind, message_ in raised:
        rest = {"InvalidValue": (option, ""), "MissingValue": (option,)}.get(kind, ())
        error = (
            commands.MissingPermissions(rcrd.Permissions.BAN_MEMBERS)
            if kind == "MissingPermissions"
            else getattr(commands, kind)(message_, *rest)
        )
        with bot.use_locale("es"):
            assert explain_error(error) == f"«{message_}»", "Add it to Core/errors.py"
        assert str(error) == message_


@pytest.mark.parametrize(
    "locale", sorted(path.name for path in (CORE / "locales").iterdir())
)
def test_rcrd_errors(locale: str, tmp_path: Path) -> None:
    texts = read(CORE / "locales" / locale / "LC_MESSAGES/messages.po")
    write(tmp_path, locale, {"roll": "tirar", "dice": "dados", "sides": "caras"})

    async def main() -> None:
        bot = make(default_locale="en", locales_path=tmp_path)
        bot.languages.chosen = lambda _: locale
        bot.languages.get = bot.languages.resolve = _language(locale)
        seen: list[tuple[Exception, str]] = []

        @group("dice", "Dice")
        async def dice(ctx: Context, sides: int) -> None: ...

        @dice.prefix_command()
        async def roll(
            ctx: Context,
            sides: Annotated[int, commands.Option(min_value=2, max_value=9)],
            names: str = "",
        ) -> None: ...

        @bot.commands.error
        async def on_error(ctx: Any, error: Exception) -> None:
            seen.append((error, explain_error(error, ctx)))

        bot.add(dice)
        for content, english, source, values in (
            (
                "!dice roll",
                "`sides` is missing. Usage: `dice roll <sides> [names]`",
                "`{option}` is missing. Usage: `{usage}`",
                {"usage": "dados tirar <caras> [names]"},
            ),
            (
                "!dice",
                "`sides` is missing. Usage: `dice <sides>`",
                "`{option}` is missing. Usage: `{usage}`",
                {"usage": "dados <caras>"},
            ),
            (
                "!dados tirar x",
                "`sides` must be a whole number.",
                "`{option}` must be a whole number.",
                {},
            ),
            (
                "!dice roll 1",
                "`sides` must be at least 2.",
                "`{option}` must be at least {value}.",
                {"value": 2},
            ),
        ):
            seen.clear()
            await bot._run_text(message(bot, content, 1))
            [(error, shown)] = seen
            assert str(error) == english  # for the logs
            assert shown == texts[source].format(option="caras", **values)

        # The errors of the modules are already written for the user.
        with bot.use_locale(locale):
            assert explain_error(commands.UsageError("This is mine")) == "This is mine"

    asyncio.run(main())


def _language(locale: str) -> Any:
    async def language(_: Any) -> str:
        return locale

    return language


def _check_module_errors() -> None:
    async def main() -> None:
        bot = SCRIPT["offline_bot"]()
        answers: list[str] = []

        async def respond(_: Any, content: str = "", **options: Any) -> None:
            parts = options.get("components") or ()
            answers.append(
                "\n".join([content, *_texts([part.to_dict() for part in parts])])
            )

        for name, content, disabled in (
            ("Economy", "!eco pay", "Economía"),
            ("Giveaways", "!giveaway start", "Sorteos"),
            ("Support", "!ticket add", "Soporte"),
            ("Music", "!music volume", "Música"),
            ("Automations", "!automation list", "Automatizaciones avanzadas"),
        ):
            await bot.load_extension(MODULES / name)
            command: Any = bot.commands
            for word in content.removeprefix("!").split():
                command = command / word
            bundle: Any = command.bundle
            offline, bot._gateway.http = bot._gateway.http, rcrd.Http("token")
            ctx: Any = bot.get_context(message(bot, content, 1), command)
            bot._gateway.http = offline
            if name == "Automations":  # it only has slash commands
                ctx = SimpleNamespace(respond=functools.partial(respond, None))
            module = type(bundle).__module__
            title = bot.switches.title(module)
            for error, expected in (
                (
                    commands.CheckFailed("You cannot use this command."),
                    "No puedes usar",
                ),
                (ModuleDisabled(title, module), f"El módulo {disabled} está apagado"),
            ):
                answers.clear()
                with bot.use_locale("es"), pytest.MonkeyPatch.context() as patch:
                    patch.setattr(Context, "respond", respond)
                    await handle_error(ctx, error, command, bot.commands)
                assert len(answers) == 1 and expected in answers[0], (name, answers)
                assert str(error).startswith(("You cannot", f"{title} is turned off"))

    asyncio.run(main())


def test_modules_translate_those_errors(process: ProcessPoolExecutor) -> None:
    process.submit(_check_module_errors).result(60)
