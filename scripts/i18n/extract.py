"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Writes the catalogs of a module or plugin, or of PikiBot/Core, with every text that can be translated.
The translations that are already there are kept, and the ones of texts that no longer exist are removed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import rcrd
from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import read_po, write_po
from rcrd import commands

sys.path.insert(0, str(Path(__file__).parents[2]))

from PikiBot.API import PikiBot
from PikiBot.Core.switches import extension_key

# ``tr`` and ``_`` are the usual names of ``Texts``, and ``translate`` is the method of the bot and the contexts.
KEYWORDS = {name: None for name in ("N_", "_", "tr", "translate")}
CORE = Path(__file__).parents[2] / "PikiBot/Core"
NAME = "Name. Lowercase, without spaces, and up to 32 characters."


def command_texts(bot: PikiBot, key: str | None) -> Iterator[tuple[str, str]]:
    """Yield the texts of the commands of an extension, with a comment for the translators.

    Without an extension, they are the ones of the help command.
    """
    for bundle in bot.bundles.values():
        if key is not None and extension_key(type(bundle).__module__) == key:
            yield bundle.name, "Title of a group of commands"
            yield bundle.description, "Description of a group of commands"
    for node in bot.commands.walk():
        if getattr(node, "extension_key", None) != key:
            continue
        path = node.qualified_name
        yield node.name, NAME if not isinstance(node, commands.ContextMenu) else path
        yield getattr(node, "description", None) or "", f"/{path}, up to 100 characters"
        yield getattr(node, "help", None) or "", f"Help of {path}"
        for option in getattr(node, "parameters", {}).values():
            yield option.name, NAME
            yield option.description or "", f"/{path} {option.name}, up to 100"
            for choice in option.resolved.choices:
                yield choice.name, f"Choice of /{path} {option.name}"


class Offline:
    """Instead of the requests to Discord, which only have a fake token here."""

    def __getattr__(self, name: str) -> Any:
        async def request(*_: Any, **__: Any) -> Any:
            raise ConnectionError("The bot is not connected to Discord")

        return request


def offline_bot() -> PikiBot:
    """A bot that can load any extension to read its commands, without connecting to anything."""
    # The music module needs a user, and its servers. It loads without any of them.
    os.environ["LAVALINK_NODE_COUNT"] = "0"
    bot = PikiBot(prefix="!", intents=rcrd.default_intents(), create_db_tables=False)
    gateway: Any = SimpleNamespace(
        http=Offline(),
        cache=None,
        authenticated_user=SimpleNamespace(id=1),
        voice_connections=[],
    )
    bot._gateway = gateway
    return bot


async def extract(path: Path) -> tuple[Catalog, Path, str]:
    """Return the template of an extension, the folder of its translations, and the catalog."""
    bot = offline_bot()
    if path == CORE:
        template = Catalog(project="PikiBot", charset="utf-8")
        add_commands(template, bot, None)
        add_code(template, path)
        return template, path / "locales", "messages"
    await bot.load_extension(path)
    [extension] = bot.extensions
    locales = extension.info.locales
    if locales is None:
        raise SystemExit(f"Add `locales: locales` to {path / 'extension.yml'} first.")

    template = Catalog(project=extension.info.name, charset="utf-8")
    template.add(extension.info.name, auto_comments=["Name of the module"])
    if extension.info.description:
        comment = "Description of the module"
        template.add(extension.info.description, auto_comments=[comment])
    if locales.commands:
        add_commands(template, bot, extension.key)
    await bot.unload_extension(extension.info.name)

    add_code(template, path)
    return template, path / locales.path, locales.catalog


def add_commands(template: Catalog, bot: PikiBot, key: str | None) -> None:
    for text, comment in command_texts(bot, key):
        if text.strip() and text != "...":
            template.add(text, auto_comments=[comment])


def add_code(template: Catalog, path: Path) -> None:
    found = extract_from_dir(
        path,
        method_map=[("**.py", "python")],
        keywords=KEYWORDS,
        comment_tags=("Translators:",),
        strip_comment_tags=True,
    )
    for file, _, message, comments, context in found:
        if message:
            # Without the line, because every change of the code would change the catalogs.
            template.add(message, None, [(file, 0)], (), comments, context=context)


def write(template: Catalog, folder: Path, locale: str, name: str) -> None:
    path = folder / locale / "LC_MESSAGES" / f"{name}.po"
    catalog = Catalog(locale.replace("-", "_"), project=template.project)
    if path.is_file():
        with path.open("rb") as file:
            catalog = read_po(file, locale.replace("-", "_"))
    catalog.update(template, no_fuzzy_matching=True, update_creation_date=False)
    catalog.obsolete.clear()
    catalog.fuzzy = False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as file:
        write_po(file, catalog, width=0, include_lineno=False, omit_header=False)
    missing = sum(1 for message in catalog if message.id and not message.string)
    print(f"{path}: {len(catalog)} texts, {missing} without a translation")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[-1])
    parser.add_argument("--extension", required=True, type=Path)
    parser.add_argument(
        "--locales", default="", help="New languages, separated by commas"
    )
    args = parser.parse_args()
    template, folder, name = asyncio.run(extract(args.extension.resolve()))
    existing = {item.name for item in folder.iterdir()} if folder.is_dir() else set()
    wanted = {item.strip() for item in args.locales.split(",") if item.strip()}
    for locale in sorted(existing | wanted):
        write(template, folder, locale, name)


if __name__ == "__main__":
    main()
