"""guild roles

Revision ID: a94c07e2d5b1
Revises: 5b7e0f4c91aa
Create Date: 2026-12-24 12:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a94c07e2d5b1"
down_revision: str | tuple[str, ...] | None = "5b7e0f4c91aa"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "dashboard_guild",
        sa.Column("roles", postgresql.JSONB(), server_default="[]", nullable=False),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_column("dashboard_guild", "roles", if_exists=True)
