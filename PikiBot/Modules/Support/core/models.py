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
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model


def _now() -> datetime:
    return datetime.now(UTC)


@database_model(table_name="support_guild")
class SupportGuild:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    # Its row is locked to get it, so two tickets never have the same number.
    last_number: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )


@database_model(table_name="support_department")
class Department:
    """The dashboard writes these rows, and the bot reads them."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(
        String(100), default="", server_default="", nullable=False
    )
    emoji: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    # The text channel where the private threads are created.
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_roles: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    agent_users: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    # Why it cannot open tickets, such as a missing permission.
    problem: Mapped[str | None] = mapped_column(String(300), nullable=True)


@database_model(table_name="support_panel")
class Panel:
    """A message with the buttons to open tickets. The bot publishes it when it is ``stale``."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(
        String(2000), default="", server_default="", nullable=False
    )
    color: Mapped[int] = mapped_column(Integer, nullable=False)
    menu: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    departments: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    stale: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    # Deleted in the dashboard. The row stays until its message is deleted too.
    removed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    # Where it was published, which can be another channel than the current one.
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    message_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    problem: Mapped[str | None] = mapped_column(String(300), nullable=True)


@database_model(table_name="support_agent")
class Agent:
    """Who can answer in each department, worked out from its roles.

    The dashboard uses it to know who can enter and who can be assigned.
    """

    department_id: Mapped[int] = mapped_column(
        ForeignKey(Department.id, ondelete="cascade"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # For the round-robin.
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (Index("support_agent_user", "guild_id", "user_id"),)


@database_model(table_name="support_ticket")
class Ticket:
    """A ticket. The thread is only where people talk: losing it does not lose the ticket."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey(Department.id, ondelete="set null"), nullable=True, index=True
    )
    requester_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    requester_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The interaction that created it, so that it is never created twice.
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    thread_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, unique=True
    )
    header_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    # List of [question, answer], as the form can change later.
    answers: Mapped[list[list[str]]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), nullable=False)
    assignee_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    assignee_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(30)), default=list, server_default="{}", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    first_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When the conversation was deleted from the database.
    erased_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    response_due: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolution_due: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The time waiting for the requester does not count for the resolution.
    paused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    paused_seconds: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # The targets that were already announced as missed, to do it only once.
    alerted: Mapped[list[str]] = mapped_column(
        ARRAY(String(12)), default=list, server_default="{}", nullable=False
    )
    last_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Whether PikiBot closed the thread. Discord archives them by itself too, which means nothing.
    locked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    # Whether the thread does not show the current state yet.
    stale: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    problem: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (
        UniqueConstraint("guild_id", "number"),
        Index("support_ticket_inbox", "guild_id", "status", "active_at"),
        Index("support_ticket_requester", "guild_id", "requester_id"),
        Index("support_ticket_stale", "id", postgresql_where=text("stale")),
    )


@database_model(table_name="support_participant")
class Participant:
    """Someone else who was added to the ticket."""

    ticket_id: Mapped[int] = mapped_column(
        ForeignKey(Ticket.id, ondelete="cascade"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)


@database_model(table_name="support_message")
class TicketMessage:
    """A temporary copy of a message, as the dashboard cannot read Discord."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey(Ticket.id, ondelete="cascade"), nullable=False
    )
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_name: Mapped[str] = mapped_column(String(100), nullable=False)
    staff: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Whether it was written in the dashboard, so PikiBot sent it.
    web: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # List of {name, url, size, type}. The URLs of Discord expire after a day.
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (Index("support_message_ticket", "ticket_id", "id"),)


@database_model(table_name="support_note")
class Note:
    """An internal note. It is never sent to Discord."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey(Ticket.id, ondelete="cascade"), nullable=False, index=True
    )
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_name: Mapped[str] = mapped_column(String(100), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )
    edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


@database_model(table_name="support_event")
class TicketEvent:
    """Something that was done in a ticket. It never has the content of messages or notes."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey(Ticket.id, ondelete="cascade"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Without an actor, PikiBot did it by itself.
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    before: Mapped[str | None] = mapped_column(String(200), nullable=True)
    after: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, nullable=False
    )


@database_model(table_name="support_action")
class Action:
    """Something that the dashboard asks for. The bot does it, and then deletes the row."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey(Ticket.id, ondelete="cascade"), nullable=False, index=True
    )
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    # pending or failed
    status: Mapped[str] = mapped_column(
        String(10), default="pending", server_default="pending", nullable=False
    )
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, server_default=text("now()")
    )
