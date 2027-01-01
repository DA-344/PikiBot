"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model


def _now() -> datetime:
    return datetime.now(UTC)


@database_model(table_name="giveaways_guild")
class GiveawayGuild:
    """The settings of a server. A server without a row uses the default ones."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    manager_roles: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    blocked_users: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    # The options new giveaways start with (see ``options.py``).
    defaults: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )


@database_model(table_name="giveaways_giveaway")
class Giveaway:
    """A giveaway. The dashboard also changes these rows, and the bot applies the changes in Discord."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    announcement_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    host_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    prize: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(
        String(1000), default="", server_default="", nullable=False
    )
    winners: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    # In seconds. Until the giveaway starts, it is how long it will last.
    duration: Mapped[int] = mapped_column(Integer, nullable=False)
    # What was left when it was paused, in seconds.
    paused_left: Mapped[int | None] = mapped_column(Integer, nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    # How many people entered, for the dashboard, which cannot read who they are.
    entries: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # Whether its message in Discord has to be edited.
    stale: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    # Why it could not continue, such as a deleted channel.
    problem: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=text("now()")
    )

    __table_args__ = (
        Index("giveaways_giveaway_guild", "guild_id", "status"),
        Index("giveaways_giveaway_message", "message_id"),
    )


@database_model(table_name="giveaways_entry")
class Entry:
    giveaway_id: Mapped[int] = mapped_column(
        ForeignKey(Giveaway.id, ondelete="cascade"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    tickets: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


@database_model(table_name="giveaways_winner")
class Winner:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    giveaway_id: Mapped[int] = mapped_column(
        ForeignKey(Giveaway.id, ondelete="cascade"), nullable=False, index=True
    )
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # The name when they won, as the dashboard cannot ask Discord for it.
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    claim_by: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Whether the message that congratulates them was sent.
    announced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (Index("giveaways_winner_user", "guild_id", "user_id"),)


@database_model(table_name="giveaways_activity")
class Activity:
    """What people did during a giveaway that requires it. Only the amounts, never the messages."""

    giveaway_id: Mapped[int] = mapped_column(
        ForeignKey(Giveaway.id, ondelete="cascade"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    messages: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Seconds in voice channels with someone else.
    voice: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
