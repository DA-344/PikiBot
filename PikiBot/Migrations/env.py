"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Literal

import dotenv
from alembic import context
from alembic.autogenerate.api import AutogenContext
from alembic.autogenerate.render import _repr_type
from alembic.operations import ops
from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.types import TypeDecorator

from PikiBot.Core.database import BaseModel
from PikiBot.Migrations.extensions import ROOT, MigratedExtension, load_models

_log = logging.getLogger("alembic.env")

_extension: MigratedExtension = context.config.attributes["extension"]
_command: str = context.config.attributes["command"]
_owners: dict[str, str] = {}


def _database_url() -> str:
    dotenv.load_dotenv(ROOT.parent / ".env")
    uri = os.environ.get("DATABASE_URI")
    if not uri:
        raise SystemExit("DATABASE_URI is not set. Add it to the .env file.")
    return uri.format(password=os.environ.get("DATABASE_PW", ""))


def _include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    # A table without a model may belong to an extension that is not installed here, or to
    # something else that uses the database, so never generate a DROP TABLE for it.
    if type_ != "table":
        return True
    if reflected and compare_to is None:
        return False
    return _owners.get(obj.key) == _extension.package


def _render_item(
    type_: str, obj: Any, autogen_context: AutogenContext
) -> str | Literal[False]:
    # Migrations must keep working if a custom type is changed or removed, so they use the type
    # it has in the database.
    if type_ == "type" and isinstance(obj, TypeDecorator):
        # The dialect of the connection would give the private types of asyncpg.
        return _repr_type(obj.load_dialect_impl(PGDialect()), autogen_context)
    return False


def _process_directives(
    _context: Any, _revision: Any, directives: list[ops.MigrationScript]
) -> None:
    # ``alembic check`` also gets here, but it needs the empty script.
    if _command == "revision" and all(
        upgrade_ops.is_empty()
        for script in directives
        for upgrade_ops in script.upgrade_ops_list
    ):
        directives.clear()
        _log.info("No changes detected, no migration was generated.")
        return

    # The bot also creates missing tables when it starts, so a new table may already be there
    # by the time its migration is applied.
    def visit(container: ops.OpContainer) -> None:
        for op in container.ops:
            if isinstance(op, ops.OpContainer):
                visit(op)
            elif isinstance(op, (ops.CreateTableOp, ops.CreateIndexOp)):
                op.if_not_exists = True

    for script in directives:
        for upgrade_ops in script.upgrade_ops_list:
            visit(upgrade_ops)


_OPTIONS: dict[str, Any] = {
    "target_metadata": BaseModel.metadata,
    "include_object": _include_object,
    "render_item": _render_item,
    "process_revision_directives": _process_directives,
    "version_table": _extension.version_table,
}


def _run(connection: Connection) -> None:
    context.configure(connection=connection, **_OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    engine = create_async_engine(
        _database_url(),
        poolclass=NullPool,
        # Needed when the database is behind a connection pooler.
        connect_args={"prepared_statement_cache_size": 0},
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
logging.getLogger("alembic").setLevel(logging.INFO)
# It logs a line for each table with an autoincremental ID, on every comparison.
logging.getLogger("alembic.ddl.postgresql").setLevel(logging.WARNING)
# Applying migrations does not need the models, so it works even if they cannot be imported.
if _command in ("revision", "check"):
    _owners.update(load_models())

if context.is_offline_mode():
    context.configure(url=_database_url(), literal_binds=True, **_OPTIONS)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_online())
