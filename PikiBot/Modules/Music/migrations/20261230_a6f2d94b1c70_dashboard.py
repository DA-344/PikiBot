"""dashboard

Revision ID: a6f2d94b1c70
Revises: c95d07f3ae12
Create Date: 2026-12-30 22:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes, stop_notifying_changes

revision: str = "a6f2d94b1c70"
down_revision: str | tuple[str, ...] | None = "c95d07f3ae12"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "music_live",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("position", sa.BigInteger(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("guild_id"),
        if_not_exists=True,
    )
    # Not seen_at, which changes all the time.
    notify_changes("music_live", "music_live", columns=("data", "position", "updated_at"))
    op.create_table(
        "music_action",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("data", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("status", sa.String(length=10), server_default="pending", nullable=False),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    # The bot wants to know the new ones, and the dashboard when they end.
    notify_changes("music_action", "music_queue")


def downgrade() -> None:
    stop_notifying_changes("music_action", "music_queue")
    op.drop_table("music_action")
    stop_notifying_changes("music_live", "music_live")
    op.drop_table("music_live")
