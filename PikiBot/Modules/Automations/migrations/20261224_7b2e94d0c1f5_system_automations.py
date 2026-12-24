"""system automations

Revision ID: 7b2e94d0c1f5
Revises: c3d85a1f7e20
Create Date: 2026-12-24 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "7b2e94d0c1f5"
down_revision: str | tuple[str, ...] | None = "c3d85a1f7e20"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "automations_system",
        sa.Column("extension", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("extension", "name"),
        if_not_exists=True,
    )
    op.create_table(
        "automations_system_disabled",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("extension", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.PrimaryKeyConstraint("guild_id", "extension", "name"),
        if_not_exists=True,
    )
    op.execute(
        "DROP TRIGGER IF EXISTS automations_notify ON automations_system_disabled"
    )
    op.execute(
        "CREATE TRIGGER automations_notify AFTER INSERT OR UPDATE OR DELETE "
        "ON automations_system_disabled FOR EACH ROW "
        "EXECUTE FUNCTION automations_notify('guild_id')"
    )


def downgrade() -> None:
    op.drop_table("automations_system_disabled")
    op.drop_table("automations_system")
