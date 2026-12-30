"""settings

Revision ID: c95d07f3ae12
Revises: 4b7e19c2d6a8
Create Date: 2026-12-30 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes, stop_notifying_changes

revision: str = "c95d07f3ae12"
down_revision: str | tuple[str, ...] | None = "4b7e19c2d6a8"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "music_guild",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "dj_roles",
            postgresql.ARRAY(sa.BigInteger()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "skip_votes", sa.String(length=4), server_default="50%", nullable=False
        ),
        sa.Column(
            "previous_votes", sa.String(length=4), server_default="50%", nullable=False
        ),
        sa.Column("panel", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.PrimaryKeyConstraint("guild_id"),
        if_not_exists=True,
    )
    notify_changes("music_guild", "music")


def downgrade() -> None:
    stop_notifying_changes("music_guild", "music")
    op.drop_table("music_guild")
