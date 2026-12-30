"""search

Revision ID: e7c40b92d1f5
Revises: a6f2d94b1c70
Create Date: 2026-12-30 23:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e7c40b92d1f5"
down_revision: str | tuple[str, ...] | None = "a6f2d94b1c70"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # What a search of the dashboard found.
    op.add_column(
        "music_action", sa.Column("result", postgresql.JSONB(), nullable=True), if_not_exists=True
    )


def downgrade() -> None:
    op.drop_column("music_action", "result", if_exists=True)
