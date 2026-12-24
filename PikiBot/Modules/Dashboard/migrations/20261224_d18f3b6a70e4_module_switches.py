"""module switches

Revision ID: d18f3b6a70e4
Revises: a94c07e2d5b1
Create Date: 2026-12-24 16:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "d18f3b6a70e4"
down_revision: str | tuple[str, ...] | None = "a94c07e2d5b1"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "dashboard_module",
        sa.Column("extension", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("extension"),
        if_not_exists=True,
    )
    op.create_table(
        "dashboard_module_disabled",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("extension", sa.String(length=100), nullable=False),
        sa.PrimaryKeyConstraint("guild_id", "extension"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_dashboard_module_disabled_extension"),
        "dashboard_module_disabled",
        ["extension"],
        if_not_exists=True,
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dashboard_module_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'pikibot_events',
                json_build_object(
                    'topic', 'modules',
                    'guild', (CASE WHEN TG_OP = 'DELETE' THEN OLD.guild_id ELSE NEW.guild_id END)::text
                )::text
            );
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        "DROP TRIGGER IF EXISTS dashboard_module_notify ON dashboard_module_disabled"
    )
    op.execute(
        "CREATE TRIGGER dashboard_module_notify AFTER INSERT OR UPDATE OR DELETE "
        "ON dashboard_module_disabled FOR EACH ROW EXECUTE FUNCTION dashboard_module_notify()"
    )


def downgrade() -> None:
    op.drop_table("dashboard_module_disabled", if_exists=True)
    op.drop_table("dashboard_module", if_exists=True)
    op.execute("DROP FUNCTION IF EXISTS dashboard_module_notify()")
