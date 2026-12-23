"""initial schema

Revision ID: 41f7a9c2e6d8
Revises:
Create Date: 2026-12-23 16:23:33.664000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "41f7a9c2e6d8"
down_revision: str | tuple[str, ...] | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "automations_guild_config",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "ignored_channels", postgresql.ARRAY(sa.BigInteger()), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "automations_guild_list",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["guild_id"], ["automations_guild_config.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id", "guild_id"),
        sa.UniqueConstraint("guild_id", "name"),
        if_not_exists=True,
    )


def downgrade() -> None:
    raise NotImplementedError("Reverting the initial schema would delete all the data.")
