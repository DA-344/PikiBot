"""voice time

Revision ID: 9c3e5a7d1b46
Revises: e06f91d3b827
Create Date: 2027-01-01 12:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision: str = "9c3e5a7d1b46"
down_revision: str | tuple[str, ...] | None = "e06f91d3b827"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE giveaways_activity ADD COLUMN IF NOT EXISTS voice integer NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE giveaways_activity DROP COLUMN IF EXISTS voice")
