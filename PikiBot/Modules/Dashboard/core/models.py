"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, String
from sqlalchemy.dialects.postgresql import JSONB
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
