"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

What the commands and the forms of the panel have in common.
"""

from __future__ import annotations

import asyncio
import pprint
from typing import TYPE_CHECKING, Any

import rcrd
import sqlalchemy

from PikiBot.API import Database

from .console import Console
from .repl import inspect_object
from .shell import run_shell
from .text import table

if TYPE_CHECKING:
    from PikiBot.API import Context

    from .console import Tinker

__all__ = ("run_python", "run_sql", "shell")

MAX_ROWS = 500


def _describe(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, rcrd.Message):
        place = value.guild_id or "@me"
        return f"https://discord.com/channels/{place}/{value.channel_id}/{value.id}"
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return pprint.pformat(value, width=90, sort_dicts=False)
    return repr(value)


async def run_python(
    tinker: Tinker, ctx: Context, code: str, *, inspect: bool = False
) -> None:
    """Run Python code and show what it prints and produces."""
    title = "🔎 Inspect" if inspect else "🐍 Python"
    async with Console(tinker, ctx, title, code, language="py") as console:

        def show(*values: Any, **options: Any) -> None:
            print(*values, **{"file": console, **options})

        async def handle(value: Any) -> Any:
            if inspect:
                console.line(inspect_object(value))
            elif value is None:
                return None
            elif isinstance(value, rcrd.File):
                return await ctx.respond(files=[value])
            elif isinstance(value, rcrd.Embed):
                return await ctx.respond(embeds=[value])
            elif isinstance(value, rcrd.MessageComponent):
                return await ctx.respond(
                    components=[value], flags=rcrd.MessageFlags.IS_COMPONENTS_V2
                )
            else:
                console.line(_describe(value))
            return None

        variables = {
            "asyncio": asyncio,
            "author": ctx.author,
            "bot": tinker.bot,
            "channel": await ctx.get_channel(),
            "ctx": ctx,
            "db": Database,
            "guild": await ctx.get_guild(),
            "message": ctx.message,
            "print": show,
            "rcrd": rcrd,
        }
        await tinker.repl.run(code, variables, handle)


async def shell(
    tinker: Tinker, ctx: Context, command: str, *, title: str = "💻 Shell"
) -> None:
    """Run a command in the shell and show its output while it runs."""
    async with Console(tinker, ctx, title, command) as console:
        code = await run_shell(command, console.write)
        console.failed = code != 0
        console.status = f"{'❌' if code else '✅'} Exit code {code}"


async def run_sql(tinker: Tinker, ctx: Context, query: str) -> None:
    """Run a query in a transaction, which is saved if it does not fail."""
    async with Console(tinker, ctx, "🗃️ SQL", query) as console:
        async with Database.acquire() as session:
            connection = await session.connection()
            # Unlike text(), this does not look for parameters such as ":name" in the query.
            result = await connection.exec_driver_sql(query)
            if not result.returns_rows:
                count = max(result.rowcount, 0)
                console.status = f"✅ {count} row{'' if count == 1 else 's'} changed"
                return
            headers = list(result.keys())
            rows = result.fetchmany(MAX_ROWS + 1)
        more = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        if rows:
            console.write(table(headers, rows))
        count = f"First {MAX_ROWS}" if more else len(rows)
        console.status = f"✅ {count} row{'' if count == 1 else 's'}"


async def schema(name: str | None = None) -> str:
    """Describe the tables of the database, or the columns of one."""

    def read(session: Any) -> str:
        inspector = sqlalchemy.inspect(session.connection())
        if name is None:
            rows = [
                (item, len(inspector.get_columns(item)))
                for item in sorted(inspector.get_table_names())
            ]
            return table(("Table", "Columns"), rows)
        keys = inspector.get_pk_constraint(name)["constrained_columns"]
        rows = [
            (
                column["name"],
                column["type"],
                "yes" if column["nullable"] else "no",
                "yes" if column["name"] in keys else "",
                column["default"] or "",
            )
            for column in inspector.get_columns(name)
        ]
        return table(("Column", "Type", "Nullable", "Key", "Default"), rows)

    async with Database.acquire() as session:
        return await session.run_sync(read)
