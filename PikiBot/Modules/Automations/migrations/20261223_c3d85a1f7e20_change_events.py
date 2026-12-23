"""change events

Revision ID: c3d85a1f7e20
Revises: 41f7a9c2e6d8
Create Date: 2026-12-23 23:40:00.000000
"""

from __future__ import annotations

from alembic import op

revision: str = "c3d85a1f7e20"
down_revision: str | tuple[str, ...] | None = "41f7a9c2e6d8"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_TABLES = {"automations_guild_config": "id", "automations_guild_list": "guild_id"}


def upgrade() -> None:
    # The name of the column with the ID of the server is the argument of the trigger. The
    # notifications only have IDs, as any role of the database can listen to them.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION automations_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'pikibot_events',
                json_build_object(
                    'topic', 'automations',
                    'guild', to_jsonb(
                        CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END
                    ) ->> TG_ARGV[0]
                )::text
            );
            RETURN NULL;
        END
        $$
        """
    )
    for table, column in _TABLES.items():
        op.execute(f"DROP TRIGGER IF EXISTS automations_notify ON {table}")
        op.execute(
            f"CREATE TRIGGER automations_notify AFTER INSERT OR UPDATE OR DELETE "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION automations_notify('{column}')"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS automations_notify ON {table}")
    op.execute("DROP FUNCTION IF EXISTS automations_notify()")
