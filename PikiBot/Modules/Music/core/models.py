"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, LargeBinary, String, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model


@database_model(table_name="music_player_snapshot")
class MusicPlayerSnapshot:
    """A player with music, to continue it if the bot stops. It is deleted when the music ends."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # A ``PlayerSnapshot``. This is not JSONB because titles can have characters it does not allow.
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # In milliseconds. It is not in ``data``, so that it can be updated without writing the queue.
    position: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The last time the bot was playing it.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


@database_model(table_name="music_guild")
class MusicGuild:
    """The settings of a server. A server without a row uses the default ones."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    dj_roles: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    # ``off``, a percentage of the listeners like ``50%``, or a number like ``3``.
    skip_votes: Mapped[str] = mapped_column(
        String(4), default="50%", server_default="50%", nullable=False
    )
    previous_votes: Mapped[str] = mapped_column(
        String(4), default="50%", server_default="50%", nullable=False
    )
    # The ``PanelOptions`` that are not the default ones.
    panel: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )


@database_model(table_name="music_live")
class MusicLive:
    """What a player is doing, for the dashboard. Only while the bot is in a channel."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # In milliseconds, when the row was updated. The dashboard calculates the current one.
    position: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Written from time to time, so that a player of a bot that was killed is not shown.
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


@database_model(table_name="music_action")
class MusicAction:
    """Something that the dashboard asks for. The bot deletes the row after doing it."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    # pending, running, failed, or done if there is a result
    status: Mapped[str] = mapped_column(
        String(10), default="pending", server_default="pending", nullable=False
    )
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # The songs that a search found. The row is deleted some time later.
    result: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
