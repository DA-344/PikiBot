"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from collections.abc import Sequence

__all__ = ("notify_changes", "stop_notifying_changes")

# Part of the name of the triggers, which PostgreSQL cuts at 63 characters.
_TOPIC = re.compile(r"[a-z][a-z0-9_]{0,39}")

# Every extension shares it, and they are migrated separately. So it is never dropped, and its
# arguments (the topic and the column with the ID of the server) cannot change their meaning.
# PostgreSQL sends the equal notifications of a transaction once.
_FUNCTION = """
CREATE OR REPLACE FUNCTION pikibot_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify(
        'pikibot_events',
        json_build_object(
            'topic', TG_ARGV[0],
            'guild', to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END) ->> TG_ARGV[1]
        )::text
    );
    RETURN NULL;
END
$$
"""


def _names(topic: str) -> tuple[str, str]:
    if not _TOPIC.fullmatch(topic):
        raise ValueError(
            f"{topic!r} is not a valid topic: use up to 40 lowercase letters, numbers and _"
        )
    return f"pikibot_notify_{topic}", f"pikibot_notify_{topic}__update"


def notify_changes(
    table: str,
    topic: str,
    *,
    guild_column: str = "guild_id",
    columns: Sequence[str] | None = None,
) -> None:
    """Announce the changes of a table as database events. Only for migrations.

    A row that is added, deleted or changed sends the topic and the ID of its server, and never any
    data. Updates that leave everything the same do not send anything.

    Parameters
    ----------
    table: :class:`str`
        The table, which must exist.
    topic: :class:`str`
        The topic to subscribe to.
    guild_column: :class:`str`
        The column with the ID of the server. A table without it needs its own trigger.
    columns: Sequence[:class:`str`] | :data:`None`
        The only columns whose updates matter. By default, all of them.

    Examples
    --------
    In a migration ::

        def upgrade() -> None:
            op.create_table("my_plugin_settings", ...)
            notify_changes("my_plugin_settings", "my_plugin")


        def downgrade() -> None:
            stop_notifying_changes("my_plugin_settings", "my_plugin")
            op.drop_table("my_plugin_settings")
    """
    # The bot imports this module through the API, and does not need Alembic.
    from alembic import op

    if columns is not None and not columns:
        raise ValueError("columns cannot be empty")
    quote = op.get_context().dialect.identifier_preparer.quote
    changed = (
        "OLD IS DISTINCT FROM NEW"
        if columns is None
        else " OR ".join(
            f"OLD.{quote(name)} IS DISTINCT FROM NEW.{quote(name)}" for name in columns
        )
    )
    always, update = _names(topic)
    column = guild_column.replace("'", "''")
    stop_notifying_changes(table, topic)
    op.execute(_FUNCTION)
    for name, event, condition in (
        (always, "INSERT OR DELETE", ""),
        (update, "UPDATE", f"WHEN ({changed}) "),
    ):
        op.execute(
            f"CREATE TRIGGER {name} AFTER {event} ON {quote(table)} FOR EACH ROW "
            f"{condition}EXECUTE FUNCTION pikibot_notify('{topic}', '{column}')"
        )


def stop_notifying_changes(table: str, topic: str) -> None:
    """Undo :func:`notify_changes`. Only for migrations. The table must exist."""
    from alembic import op

    quote = op.get_context().dialect.identifier_preparer.quote
    for name in _names(topic):
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {quote(table)}")
