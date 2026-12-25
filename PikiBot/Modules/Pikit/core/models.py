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
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model

__all__ = (
    "Baseline",
    "Comment",
    "Guild",
    "History",
    "Notice",
    "Proposal",
    "Request",
    "Review",
    "Reviewer",
    "Revision",
    "Run",
    "Settings",
    "Snapshot",
    "Step",
    "Template",
)


def _now() -> datetime:
    return datetime.now(UTC)


def _small(name: str) -> CheckConstraint:
    # The dashboard writes the operations too, so the database checks their size. The CASE is because
    # PostgreSQL does not evaluate the conditions of an AND in order.
    return CheckConstraint(
        "CASE WHEN jsonb_typeof(operations) = 'array' "
        "THEN jsonb_array_length(operations) <= 100 AND octet_length(operations::text) <= 65536 "
        "ELSE false END",
        name=name,
    )


def _created() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        default=_now,
        server_default=text("now()"),
        nullable=False,
    )


@database_model(table_name="pikit_guild")
class Guild:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    # A trigger numbers the proposals, as the dashboard adds them too.
    last_number: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    # Who is applying something here. It expires, in case the bot stops before releasing it.
    lock_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lock_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


@database_model(table_name="pikit_proposal")
class Proposal:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Set by a trigger, which also limits how many can be open.
    number: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    title: Mapped[str] = mapped_column(
        String(100), default="", server_default="", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(10), default="draft", server_default="draft", nullable=False
    )
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_name: Mapped[str] = mapped_column(String(100), nullable=False)
    schema: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default="1", nullable=False
    )
    # What is being edited. A version is a copy that never changes.
    operations: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    # It grows when the title or the operations change, to notice that someone else did it.
    edit: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    # How the operations compare with the server, for the ``edit`` that it says.
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    undoes_id: Mapped[int | None] = mapped_column(
        ForeignKey("pikit_proposal.id", ondelete="set null"), nullable=True
    )
    # When it is applied, only while it is waiting for it.
    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Who scheduled it, what they accepted, and the status to go back to.
    schedule: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _created()

    __table_args__ = (
        CheckConstraint(
            "(status = 'scheduled') = (scheduled_at IS NOT NULL AND schedule IS NOT NULL)",
            name="pikit_proposal_schedule",
        ),
        Index(
            "pikit_proposal_scheduled",
            "scheduled_at",
            postgresql_where=text("status = 'scheduled'"),
        ),
        UniqueConstraint("guild_id", "number", name="pikit_proposal_number"),
        _small("pikit_proposal_operations"),
        Index("pikit_proposal_list", "guild_id", "status", "number"),
        Index("pikit_proposal_undoes", "undoes_id"),
    )


@database_model(table_name="pikit_revision")
class Revision:
    """A version: a list of operations that never changes."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    schema: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default="1", nullable=False
    )
    operations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        UniqueConstraint("proposal_id", "number", name="pikit_revision_number"),
        CheckConstraint("number BETWEEN 1 AND 50", name="pikit_revision_limit"),
        _small("pikit_revision_operations"),
    )


@database_model(table_name="pikit_run")
class Run:
    """An attempt to make the changes in Discord."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"), nullable=False, index=True
    )
    revision_id: Mapped[int] = mapped_column(
        ForeignKey(Revision.id, ondelete="cascade"), nullable=False
    )
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The owner of the server applied it without the approvals that it needed.
    bypassed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(10), default="running", server_default="running", nullable=False
    )
    error: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # When it goes on, if Discord asked to wait or is not answering.
    retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime] = _created()
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        # One at a time in each server, whatever happens with the lock.
        Index(
            "pikit_run_running",
            "guild_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )


@database_model(table_name="pikit_step")
class Step:
    """Each change of a run. It is saved before asking Discord for it, and after its answer."""

    run_id: Mapped[int] = mapped_column(
        ForeignKey(Run.id, ondelete="cascade"), primary_key=True
    )
    position: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False
    )
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    operation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # pending, running, done, skipped, failed or unknown
    status: Mapped[str] = mapped_column(
        String(10), default="pending", server_default="pending", nullable=False
    )
    error: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # What there was right before the change, to be able to undo it.
    before: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # What Discord saved, which can be written in another way.
    result: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)


@database_model(table_name="pikit_history")
class History:
    """What changed in the server. It is kept even if the proposal is deleted."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposal_id: Mapped[int | None] = mapped_column(
        ForeignKey(Proposal.id, ondelete="set null"), nullable=True, index=True
    )
    # Without them if it was changed directly in Discord and it is not certain who did it.
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Whether it was changed with Pikit, and not directly in Discord.
    is_ours: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    # The same for everything that changed together.
    batch: Mapped[str | None] = mapped_column(String(32), nullable=True)
    type: Mapped[str] = mapped_column(String(10), nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    path: Mapped[str] = mapped_column(String(80), nullable=False)
    # A value can be null, which is not the same as not having one.
    before: Mapped[Any] = mapped_column(JSONB, nullable=False)
    after: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # How everything that it mentions was called, by its ID.
    names: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    created_at: Mapped[datetime] = _created()

    __table_args__ = (Index("pikit_history_list", "guild_id", "id"),)


@database_model(table_name="pikit_snapshot")
class Snapshot:
    """How the server was the last time that someone opened the editor."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    schema: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default="1", nullable=False
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    taken_at: Mapped[datetime] = _created()


@database_model(table_name="pikit_request")
class Request:
    """Something that the dashboard asks the bot to do. It is deleted when it is done."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    proposal_id: Mapped[int | None] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"), nullable=True, index=True
    )
    actor_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # check, apply, undo, cancel, review, draft, approve, changes, restore, schedule, unschedule,
    # duplicate or template
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # The ``edit`` that they were looking at.
    edit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # They said yes again, for what needs its own confirmation.
    confirmed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # What a review says, the part of the history to undo, a date or a template.
    data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(10), default="pending", server_default="pending", nullable=False
    )
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    error: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        CheckConstraint("octet_length(data::text) <= 16384", name="pikit_request_data"),
    )


@database_model(table_name="pikit_template")
class Template:
    """Some changes to use again. The dashboard writes them, and a trigger limits how many there are."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_name: Mapped[str] = mapped_column(String(100), nullable=False)
    schema: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default="1", nullable=False
    )
    operations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    # How everything that they mention was called, to look for it in another server.
    names: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        _small("pikit_template_operations"),
        CheckConstraint(
            "octet_length(names::text) <= 65536", name="pikit_template_names"
        ),
    )


@database_model(table_name="pikit_settings")
class Settings:
    """What each server chose. The dashboard writes it."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # How many approvals a proposal needs. Without them, whoever can apply it can do it directly.
    approvals: Mapped[int] = mapped_column(
        SmallInteger, default=0, server_default="0", nullable=False
    )
    # Who can approve. Without any role, whoever can manage the server.
    reviewer_roles: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, server_default="{}", nullable=False
    )
    own_approval: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Sensitive changes need an approval even if the rest do not.
    sensitive: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    history: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    keep_days: Mapped[int] = mapped_column(
        SmallInteger, default=365, server_default="365", nullable=False
    )
    updated_at: Mapped[datetime] = _created()

    __table_args__ = (
        CheckConstraint("approvals BETWEEN 0 AND 5", name="pikit_settings_approvals"),
        CheckConstraint("keep_days IN (30, 90, 365)", name="pikit_settings_keep"),
        CheckConstraint(
            "cardinality(reviewer_roles) <= 25", name="pikit_settings_roles"
        ),
    )


@database_model(table_name="pikit_reviewer")
class Reviewer:
    """Whether someone can review. The bot says it, because the dashboard does not know the roles."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    can_review: Mapped[bool] = mapped_column(Boolean, nullable=False)
    checked_at: Mapped[datetime] = _created()


@database_model(table_name="pikit_review")
class Review:
    """What someone thinks of a version. Whether it counts is checked again when applying."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"), nullable=False, index=True
    )
    revision_id: Mapped[int] = mapped_column(
        ForeignKey(Revision.id, ondelete="cascade"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # approve or changes
    verdict: Mapped[str] = mapped_column(String(10), nullable=False)
    text: Mapped[str] = mapped_column(
        String(2000), default="", server_default="", nullable=False
    )
    created_at: Mapped[datetime] = _created()


@database_model(table_name="pikit_comment")
class Comment:
    """Something that someone wrote in the dashboard, about a proposal or one of its changes."""

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"), nullable=False, index=True
    )
    author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The change that it is about, as it was then.
    operation: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    text: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = _created()

    __table_args__ = (
        CheckConstraint(
            "octet_length(operation::text) <= 16384", name="pikit_comment_operation"
        ),
    )


@database_model(table_name="pikit_notice")
class Notice:
    """The message of a proposal in Discord, which is edited instead of sending more."""

    proposal_id: Mapped[int] = mapped_column(
        ForeignKey(Proposal.id, ondelete="cascade"),
        primary_key=True,
        autoincrement=False,
    )
    channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Without it, it could not be sent or someone deleted it.
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # What it says. When it is not the same anymore, it is edited.
    shown: Mapped[str] = mapped_column(String(100), nullable=False)


@database_model(table_name="pikit_baseline")
class Baseline:
    """How the server was the last time that its changes were looked at."""

    guild_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    taken_at: Mapped[datetime] = _created()
