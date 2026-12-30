"""role access

Revision ID: e47a90c6d5f3
Revises: f2c61b8e93d7
Create Date: 2026-12-30 18:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes, stop_notifying_changes

revision: str = "e47a90c6d5f3"
down_revision: str | tuple[str, ...] | None = "f2c61b8e93d7"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "dashboard_access",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("role_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "allow",
            postgresql.ARRAY(sa.String(length=32)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "deny",
            postgresql.ARRAY(sa.String(length=32)),
            server_default="{}",
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("guild_id", "role_id"),
        if_not_exists=True,
    )
    notify_changes("dashboard_access", "access")


def downgrade() -> None:
    stop_notifying_changes("dashboard_access", "access")
    op.drop_table("dashboard_access")
