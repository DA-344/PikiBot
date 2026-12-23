"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import argparse
from pathlib import Path

from alembic.config import CommandLine, Config

from .extensions import MigratedExtension, discover

_FILE_TEMPLATE = "%%(year)d%%(month).2d%%(day).2d_%%(rev)s_%%(slug)s"


def _alembic(extension: MigratedExtension, *args: str) -> None:
    """Run an Alembic command on the migrations of one extension."""
    command_line = CommandLine(prog="alembic")
    options = command_line.parser.parse_args(args)
    if not hasattr(options, "cmd"):
        command_line.parser.error("too few arguments")

    config = Config(
        cmd_opts=options,
        attributes={"extension": extension, "command": options.cmd[0].__name__},
    )
    for name, path in (
        ("script_location", Path(__file__).parent),
        ("version_locations", extension.migrations),
    ):
        config.set_main_option(name, str(path).replace("%", "%%"))
    # Without this, paths are also split on spaces.
    config.set_main_option("path_separator", "os")
    config.set_main_option("file_template", _FILE_TEMPLATE)

    print(f"== {extension.kind}/{extension.name}", flush=True)
    command_line.run_cmd(config, options)


def _names(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names:
        raise argparse.ArgumentTypeError("expected at least one name")
    return names


def _parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    for kind in ("modules", "plugins"):
        parser.add_argument(
            f"--{kind}",
            type=_names,
            metavar="NAME[,NAME...]",
            help=f"folder names of the {kind} to include",
        )
    return parser


def _select(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> list[MigratedExtension]:
    """Get the extensions that were asked for, or all of them if none were."""
    extensions = discover()
    if args.modules is None and args.plugins is None:
        return extensions

    selected: list[MigratedExtension] = []
    for kind, names in (("Modules", args.modules), ("Plugins", args.plugins)):
        available = {e.name.casefold(): e for e in extensions if e.kind == kind}
        for name in names or ():
            extension = available.get(name.casefold())
            if extension is None:
                installed = ", ".join(e.name for e in available.values()) or "none"
                parser.error(f"{name!r} is not in {kind} (installed: {installed})")
            if extension not in selected:
                selected.append(extension)
    return selected


def upgrade() -> None:
    """Apply the pending migrations."""
    parser = _parser("Apply the pending migrations of every module and plugin.")
    args = parser.parse_args()
    for extension in _select(parser, args):
        if extension.has_migrations():
            _alembic(extension, "upgrade", "head")
        elif args.modules or args.plugins:
            print(f"== {extension.kind}/{extension.name} has no migrations")


def revision() -> None:
    """Generate migrations from the differences between the models and the database."""
    parser = _parser("Generate a migration for each module and plugin that changed.")
    parser.add_argument("message", help="what changed")
    args = parser.parse_args()
    for extension in _select(parser, args):
        if extension.models():
            _alembic(
                extension, "revision", "--autogenerate", f"--message={args.message}"
            )
        elif args.modules or args.plugins:
            print(f"== {extension.kind}/{extension.name} has no models")


def alembic() -> None:
    """Run any Alembic command on the given extensions."""
    parser = _parser("Run an Alembic command on the given modules and plugins.")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Alembic arguments")
    args = parser.parse_args()
    # These commands include reverting migrations, so they never apply to everything by default.
    if args.modules is None and args.plugins is None:
        parser.error("--modules or --plugins is required")
    for extension in _select(parser, args):
        _alembic(extension, *args.command)
