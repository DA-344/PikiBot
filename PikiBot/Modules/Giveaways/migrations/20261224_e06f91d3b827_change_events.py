"""change events

Revision ID: e06f91d3b827
Revises: 7d2a4be190c5
Create Date: 2026-12-24 12:10:00.000000
"""

from __future__ import annotations

from alembic import op

revision: str = "e06f91d3b827"
down_revision: str | tuple[str, ...] | None = "7d2a4be190c5"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_TABLES = {
    "giveaways_guild": "id",
    "giveaways_giveaway": "guild_id",
    "giveaways_winner": "guild_id",
}


def upgrade() -> None:
    # The name of the column with the ID of the server is the argument of the trigger. The
    # notifications only have IDs, as any role of the database can listen to them.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION giveaways_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'pikibot_events',
                json_build_object(
                    'topic', 'giveaways',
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
        for name, event, condition in (
            ("giveaways_notify", "INSERT OR DELETE", ""),
            # The participants are counted again often, and most of the times nothing changes.
            ("giveaways_notify_update", "UPDATE", "WHEN (OLD IS DISTINCT FROM NEW)"),
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
            op.execute(
                f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW "
                f"{condition} EXECUTE FUNCTION giveaways_notify('{column}')"
            )


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS giveaways_notify ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS giveaways_notify_update ON {table}")
    op.execute("DROP FUNCTION IF EXISTS giveaways_notify()")
