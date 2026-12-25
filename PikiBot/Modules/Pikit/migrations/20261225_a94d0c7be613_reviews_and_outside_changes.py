"""reviews, and changes from outside

Revision ID: a94d0c7be613
Revises: 7c1e5a90d442
Create Date: 2026-12-25 23:00:00
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes

revision: str = "a94d0c7be613"
down_revision: str | tuple[str, ...] | None = "7c1e5a90d442"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def _id() -> sa.Column[int]:
    return sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False)


def _guild(name: str = "guild_id") -> sa.Column[int]:
    return sa.Column(name, sa.BigInteger(), autoincrement=False, nullable=False)


def _flag(name: str, default: str) -> sa.Column[bool]:
    return sa.Column(name, sa.Boolean(), server_default=default, nullable=False)


def _date(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    )


def _proposal() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["proposal_id"], ["pikit_proposal.id"], ondelete="cascade"
    )


def upgrade() -> None:
    op.add_column("pikit_run", _flag("bypassed", "false"))
    op.alter_column(
        "pikit_history", "actor_id", existing_type=sa.BigInteger(), nullable=True
    )
    op.add_column("pikit_history", _flag("is_ours", "true"))
    op.add_column(
        "pikit_history", sa.Column("batch", sa.String(length=32), nullable=True)
    )
    op.add_column("pikit_request", sa.Column("data", _JSON, nullable=True))
    op.create_check_constraint(
        "pikit_request_data", "pikit_request", "octet_length(data::text) <= 16384"
    )
    op.create_table(
        "pikit_settings",
        _guild(),
        sa.Column("approvals", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column(
            "reviewer_roles",
            postgresql.ARRAY(sa.BigInteger()),
            server_default="{}",
            nullable=False,
        ),
        _flag("own_approval", "false"),
        _flag("sensitive", "false"),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        _flag("history", "true"),
        sa.Column("keep_days", sa.SmallInteger(), server_default="365", nullable=False),
        _date("updated_at"),
        sa.CheckConstraint(
            "approvals BETWEEN 0 AND 5", name="pikit_settings_approvals"
        ),
        sa.CheckConstraint("keep_days IN (30, 90, 365)", name="pikit_settings_keep"),
        sa.CheckConstraint(
            "cardinality(reviewer_roles) <= 25", name="pikit_settings_roles"
        ),
        sa.PrimaryKeyConstraint("guild_id"),
    )
    op.create_table(
        "pikit_reviewer",
        _guild(),
        _guild("user_id"),
        sa.Column("can_review", sa.Boolean(), nullable=False),
        _date("checked_at"),
        sa.PrimaryKeyConstraint("guild_id", "user_id"),
    )
    op.create_table(
        "pikit_review",
        _id(),
        _guild(),
        _guild("proposal_id"),
        _guild("revision_id"),
        _guild("user_id"),
        sa.Column("user_name", sa.String(length=100), nullable=False),
        sa.Column("verdict", sa.String(length=10), nullable=False),
        sa.Column("text", sa.String(length=2000), server_default="", nullable=False),
        _date("created_at"),
        _proposal(),
        sa.ForeignKeyConstraint(
            ["revision_id"], ["pikit_revision.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "pikit_comment",
        _id(),
        _guild(),
        _guild("proposal_id"),
        _guild("author_id"),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column("operation", _JSON, nullable=True),
        sa.Column("text", sa.String(length=2000), nullable=False),
        _date("created_at"),
        sa.CheckConstraint(
            "octet_length(operation::text) <= 16384", name="pikit_comment_operation"
        ),
        _proposal(),
        sa.PrimaryKeyConstraint("id"),
    )
    for table in ("pikit_review", "pikit_comment"):
        op.create_index(f"ix_{table}_proposal_id", table, ["proposal_id"])
    op.create_table(
        "pikit_notice",
        _guild("proposal_id"),
        _guild("channel_id"),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("shown", sa.String(length=100), nullable=False),
        _proposal(),
        sa.PrimaryKeyConstraint("proposal_id"),
    )
    op.create_table(
        "pikit_baseline",
        _guild(),
        sa.Column("data", _JSON, nullable=False),
        _date("taken_at"),
        sa.PrimaryKeyConstraint("guild_id"),
    )
    notify_changes("pikit_review", "pikit")
    notify_changes("pikit_comment", "pikit")
    notify_changes("pikit_history", "pikit")
    notify_changes("pikit_reviewer", "pikit", columns=["can_review"])
    # Both the pages of the dashboard and the bot have to know about it.
    notify_changes("pikit_settings", "pikit_queue")


def downgrade() -> None:
    raise NotImplementedError("Reverting it would delete the reviews and the history.")
