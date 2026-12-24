"""prefix and docs

Revision ID: f2c61b8e93d7
Revises: d18f3b6a70e4
Create Date: 2026-12-24 17:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f2c61b8e93d7"
down_revision: str | tuple[str, ...] | None = "d18f3b6a70e4"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "dashboard_settings",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("prefix", sa.String(length=5), nullable=False),
        sa.CheckConstraint("prefix <> ''", name="dashboard_settings_prefix"),
        sa.PrimaryKeyConstraint("guild_id"),
        if_not_exists=True,
    )
    op.create_table(
        "dashboard_docs",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    # The notifications never have the prefix, as any role of the database can listen to them.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dashboard_settings_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'pikibot_events',
                json_build_object(
                    'topic', 'settings',
                    'guild', (CASE WHEN TG_OP = 'DELETE' THEN OLD.guild_id ELSE NEW.guild_id END)::text
                )::text
            );
            RETURN NULL;
        END
        $$
        """
    )
    # The commands are the same in every server.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dashboard_docs_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('pikibot_events', '{"topic": "docs", "guild": null}');
            RETURN NULL;
        END
        $$
        """
    )
    for name in ("settings", "docs"):
        op.execute(
            f"DROP TRIGGER IF EXISTS dashboard_{name}_notify ON dashboard_{name}"
        )
        op.execute(
            f"CREATE TRIGGER dashboard_{name}_notify AFTER INSERT OR UPDATE OR DELETE "
            f"ON dashboard_{name} FOR EACH ROW EXECUTE FUNCTION dashboard_{name}_notify()"
        )


def downgrade() -> None:
    op.drop_table("dashboard_docs", if_exists=True)
    op.drop_table("dashboard_settings", if_exists=True)
    op.execute("DROP FUNCTION IF EXISTS dashboard_docs_notify()")
    op.execute("DROP FUNCTION IF EXISTS dashboard_settings_notify()")
