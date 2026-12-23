"""initial schema

Revision ID: 5b7e0f4c91aa
Revises:
Create Date: 2026-12-23 23:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5b7e0f4c91aa"
down_revision: str | tuple[str, ...] | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "dashboard_guild",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("icon", sa.String(length=64), nullable=True),
        sa.Column("channels", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dashboard_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'pikibot_events',
                json_build_object(
                    'topic', 'dashboard',
                    'guild', (CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END)::text
                )::text
            );
            RETURN NULL;
        END
        $$
        """
    )
    op.execute("DROP TRIGGER IF EXISTS dashboard_notify ON dashboard_guild")
    op.execute(
        "CREATE TRIGGER dashboard_notify AFTER INSERT OR UPDATE OR DELETE "
        "ON dashboard_guild FOR EACH ROW EXECUTE FUNCTION dashboard_notify()"
    )


def downgrade() -> None:
    raise NotImplementedError("Reverting the initial schema would delete all the data.")
