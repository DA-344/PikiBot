"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model


@database_model(table_name="dashboard_guild")
class DashboardGuild:
    """A server the bot is in. The dashboard reads it instead of having the token of the bot."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # List of {id, name, type, position, parent_id}, with the IDs as strings.
    channels: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    # List of {id, name, color, position, mentionable, giveable}, without @everyone. The bot can give the
    # giveable ones: they are below its own role, and they cannot be used to moderate the server.
    roles: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default="[]", nullable=False
    )


@database_model(table_name="dashboard_module")
class ModuleInfo:
    """A module or plugin that servers can turn off. The bot writes them for the dashboard."""

    # Its folder, such as Modules.Support.
    extension: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)


@database_model(table_name="dashboard_module_disabled")
class DisabledModule:
    """A module that a server turned off. New ones are on, and only the dashboard writes here."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    extension: Mapped[str] = mapped_column(String(100), primary_key=True, index=True)


@database_model(table_name="dashboard_settings")
class GuildSettings:
    """What a server chose for the whole bot. Only the dashboard writes here."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # Without a value, the default of the bot is used. An empty prefix would turn every message into
    # a command.
    prefix: Mapped[str | None] = mapped_column(
        String(5),
        CheckConstraint("prefix <> ''", name="dashboard_settings_prefix"),
        nullable=True,
    )
    # A code such as es or pt-BR. Without a value, it is the one that the server has in Discord.
    language: Mapped[str | None] = mapped_column(
        String(10),
        CheckConstraint("language <> ''", name="dashboard_settings_language"),
        nullable=True,
    )


@database_model(table_name="dashboard_access")
class RoleAccess:
    """What a role can use in the dashboard, like the permissions of a role in a channel.

    Only the dashboard reads and writes it. The bot has the table because it runs the migrations.
    """

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    role_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # Names of sections, such as "giveaways". The ones in neither of them are inherited.
    allow: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default="{}", nullable=False
    )
    deny: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default="{}", nullable=False
    )


@database_model(table_name="dashboard_docs")
class Docs:
    """The commands of the bot, which the dashboard explains. It only has one row."""

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    # What PikiBot.API.describe_commands returns.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
