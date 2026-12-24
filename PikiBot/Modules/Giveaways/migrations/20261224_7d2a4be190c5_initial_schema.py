"""initial schema

Revision ID: 7d2a4be190c5
Revises:
Create Date: 2026-12-24 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7d2a4be190c5"
down_revision: str | tuple[str, ...] | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "giveaways_guild",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "manager_roles",
            postgresql.ARRAY(sa.BigInteger()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "blocked_users",
            postgresql.ARRAY(sa.BigInteger()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("defaults", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "giveaways_giveaway",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("announcement_id", sa.BigInteger(), nullable=True),
        sa.Column("host_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("prize", sa.String(length=200), nullable=False),
        sa.Column(
            "description", sa.String(length=1000), server_default="", nullable=False
        ),
        sa.Column("winners", sa.Integer(), server_default="1", nullable=False),
        sa.Column("duration", sa.Integer(), nullable=False),
        sa.Column("paused_left", sa.Integer(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("options", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("entries", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "stale", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("problem", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "giveaways_giveaway_guild",
        "giveaways_giveaway",
        ["guild_id", "status"],
        if_not_exists=True,
    )
    op.create_index(
        "giveaways_giveaway_message",
        "giveaways_giveaway",
        ["message_id"],
        if_not_exists=True,
    )
    op.create_table(
        "giveaways_entry",
        sa.Column("giveaway_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("tickets", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["giveaway_id"], ["giveaways_giveaway.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("giveaway_id", "user_id"),
        if_not_exists=True,
    )
    op.create_table(
        "giveaways_winner",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("giveaway_id", sa.BigInteger(), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("claim_by", sa.DateTime(timezone=True), nullable=True),
        sa.Column("announced", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["giveaway_id"], ["giveaways_giveaway.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_giveaways_winner_giveaway_id",
        "giveaways_winner",
        ["giveaway_id"],
        if_not_exists=True,
    )
    op.create_index(
        "giveaways_winner_user",
        "giveaways_winner",
        ["guild_id", "user_id"],
        if_not_exists=True,
    )
    op.create_table(
        "giveaways_activity",
        sa.Column("giveaway_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("messages", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["giveaway_id"], ["giveaways_giveaway.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("giveaway_id", "user_id"),
        if_not_exists=True,
    )


def downgrade() -> None:
    raise NotImplementedError("Reverting the initial schema would delete all the data.")
