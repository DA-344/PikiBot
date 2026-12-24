"""change events

Revision ID: c3a85d17f0be
Revises: 4b77d51574ef
Create Date: 2026-12-24 13:10:00.000000
"""

from __future__ import annotations

from alembic import op

revision: str = "c3a85d17f0be"
down_revision: str | tuple[str, ...] | None = "4b77d51574ef"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# ``support`` is for the pages of the dashboard, ``support_queue`` for what the dashboard asks the
# bot, and ``support_config`` for both.
_TRIGGERS = (
    ("support_department", "support_config", "INSERT OR DELETE", ""),
    (
        "support_department",
        "support_config",
        "UPDATE",
        "WHEN (OLD IS DISTINCT FROM NEW)",
    ),
    ("support_panel", "support_config", "INSERT OR DELETE", ""),
    ("support_panel", "support_config", "UPDATE", "WHEN (OLD IS DISTINCT FROM NEW)"),
    ("support_agent", "support", "INSERT OR DELETE OR UPDATE OF name", ""),
    # Not the columns that only the bot uses to show the ticket in its thread.
    (
        "support_ticket",
        "support",
        "INSERT OR DELETE OR UPDATE OF status, priority, department_id, assignee_id, tags, "
        "active_at, thread_id, first_response_at, alerted, erased_at, problem",
        "",
    ),
    ("support_message", "support", "INSERT OR DELETE OR UPDATE", ""),
    ("support_note", "support", "INSERT OR DELETE OR UPDATE", ""),
    ("support_participant", "support", "INSERT OR DELETE", ""),
    ("support_action", "support_queue", "INSERT", ""),
    # Whoever asked for it is waiting for this.
    ("support_action", "support", "DELETE OR UPDATE OF status", ""),
)


def upgrade() -> None:
    # The topic is the argument of the trigger. The notifications only have the ID of the server, as
    # any role of the database can listen to them. Equal ones in a transaction are sent once.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION support_notify() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            data jsonb := to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END);
            guild text := data ->> 'guild_id';
        BEGIN
            IF guild IS NULL THEN
                SELECT guild_id::text INTO guild FROM support_ticket
                WHERE id = (data ->> 'ticket_id')::bigint;
            END IF;
            IF guild IS NOT NULL THEN
                PERFORM pg_notify(
                    'pikibot_events',
                    json_build_object('topic', TG_ARGV[0], 'guild', guild)::text
                );
            END IF;
            RETURN NULL;
        END
        $$
        """
    )
    for index, (table, topic, event, condition) in enumerate(_TRIGGERS):
        name = f"support_notify_{index}"
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
        op.execute(
            f"CREATE TRIGGER {name} AFTER {event} ON {table} FOR EACH ROW "
            f"{condition} EXECUTE FUNCTION support_notify('{topic}')"
        )


def downgrade() -> None:
    for index, trigger in enumerate(_TRIGGERS):
        op.execute(f"DROP TRIGGER IF EXISTS support_notify_{index} ON {trigger[0]}")
    op.execute("DROP FUNCTION IF EXISTS support_notify()")
