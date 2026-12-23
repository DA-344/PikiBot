"""change events

Revision ID: e19b64d2c057
Revises: 8c1d5e0a73b4
Create Date: 2026-12-23 23:40:00.000000
"""

from __future__ import annotations

from alembic import op

revision: str = "e19b64d2c057"
down_revision: str | tuple[str, ...] | None = "8c1d5e0a73b4"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_TABLES = (
    "eco_country",
    "eco_currency",
    "eco_citizen",
    "eco_company",
    "eco_rule",
    "eco_stat_snapshot",
)


def upgrade() -> None:
    # The notifications only have IDs, as any role of the database can listen to them. PostgreSQL
    # sends the repeated ones of a transaction once.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION eco_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            changed jsonb := to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END);
            guild text := changed ->> 'guild_id';
        BEGIN
            IF guild IS NULL THEN
                SELECT guild_id::text INTO guild FROM eco_country
                WHERE id = (changed ->> 'country_id')::bigint;
            END IF;
            IF guild IS NOT NULL THEN
                PERFORM pg_notify(
                    'pikibot_events',
                    json_build_object('topic', 'economy', 'guild', guild)::text
                );
            END IF;
            RETURN NULL;
        END
        $$
        """
    )
    for table in _TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS eco_notify ON {table}")
        op.execute(
            f"CREATE TRIGGER eco_notify AFTER INSERT OR UPDATE OR DELETE "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION eco_notify()"
        )
    # The accounts of citizens and companies change constantly, and only the treasury is public.
    op.execute("DROP TRIGGER IF EXISTS eco_notify ON eco_account")
    op.execute(
        "CREATE TRIGGER eco_notify AFTER UPDATE OF balance ON eco_account FOR EACH ROW "
        "WHEN (NEW.kind = 'treasury' AND NEW.balance IS DISTINCT FROM OLD.balance) "
        "EXECUTE FUNCTION eco_notify()"
    )


def downgrade() -> None:
    for table in (*_TABLES, "eco_account"):
        op.execute(f"DROP TRIGGER IF EXISTS eco_notify ON {table}")
    op.execute("DROP FUNCTION IF EXISTS eco_notify()")
