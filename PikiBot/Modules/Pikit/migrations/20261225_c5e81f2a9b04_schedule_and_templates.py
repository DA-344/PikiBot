"""schedule, and templates

Revision ID: c5e81f2a9b04
Revises: a94d0c7be613
Create Date: 2026-12-25 23:30:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes

revision: str = "c5e81f2a9b04"
down_revision: str | tuple[str, ...] | None = "a94d0c7be613"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())
_LIMIT_TEMPLATES = """
CREATE OR REPLACE FUNCTION pikit_limit_templates() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('pikit_template'), hashtext(NEW.guild_id::text));
    IF (SELECT count(*) FROM pikit_template WHERE guild_id = NEW.guild_id) >= 25 THEN
        RAISE EXCEPTION 'too many templates'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'pikit_template_limit';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.add_column(
        "pikit_proposal",
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("pikit_proposal", sa.Column("schedule", _JSON, nullable=True))
    op.create_check_constraint(
        "pikit_proposal_schedule",
        "pikit_proposal",
        "(status = 'scheduled') = (scheduled_at IS NOT NULL AND schedule IS NOT NULL)",
    )
    op.create_index(
        "pikit_proposal_scheduled",
        "pikit_proposal",
        ["scheduled_at"],
        postgresql_where=sa.text("status = 'scheduled'"),
    )
    op.create_table(
        "pikit_template",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column("schema", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("operations", _JSON, nullable=False),
        sa.Column("names", _JSON, server_default="{}", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "CASE WHEN jsonb_typeof(operations) = 'array' "
            "THEN jsonb_array_length(operations) <= 100 AND octet_length(operations::text) <= 65536 "
            "ELSE false END",
            name="pikit_template_operations",
        ),
        sa.CheckConstraint(
            "octet_length(names::text) <= 65536", name="pikit_template_names"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pikit_template_guild_id", "pikit_template", ["guild_id"])
    op.execute(_LIMIT_TEMPLATES)
    op.execute("REVOKE ALL ON FUNCTION pikit_limit_templates() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER pikit_limit_templates BEFORE INSERT ON pikit_template "
        "FOR EACH ROW EXECUTE FUNCTION pikit_limit_templates()"
    )
    notify_changes("pikit_template", "pikit")


def downgrade() -> None:
    raise NotImplementedError("Reverting it would delete the templates.")
