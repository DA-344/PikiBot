"""initial schema

Revision ID: 213b8e2cb001
Revises:
Create Date: 2026-12-25 17:59:57.583024
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from PikiBot.API import notify_changes

revision: str = "213b8e2cb001"
down_revision: str | tuple[str, ...] | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# The dashboard adds proposals without being able to change ``pikit_guild``, so this runs as the
# owner of the tables. The row of the server is locked, so two proposals never have the same number
# and the limit cannot be passed by adding several at once.
_NUMBER_PROPOSAL = """
CREATE OR REPLACE FUNCTION pikit_number_proposal() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    INSERT INTO pikit_guild AS g (id, last_number) VALUES (NEW.guild_id, 1)
        ON CONFLICT (id) DO UPDATE SET last_number = g.last_number + 1
        RETURNING g.last_number INTO NEW.number;
    IF (SELECT count(*) FROM pikit_proposal WHERE guild_id = NEW.guild_id
        AND status NOT IN ('applied', 'partial', 'cancelled')) >= 25 THEN
        RAISE EXCEPTION 'too many open proposals'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'pikit_proposal_open';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "pikit_guild",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("last_number", sa.Integer(), server_default="0", nullable=False),
        sa.Column("lock_token", sa.String(length=32), nullable=True),
        sa.Column("lock_until", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_table(
        "pikit_proposal",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), server_default="0", nullable=False),
        sa.Column("title", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "status", sa.String(length=10), server_default="draft", nullable=False
        ),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("author_name", sa.String(length=100), nullable=False),
        sa.Column("schema", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column(
            "operations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("edit", sa.Integer(), server_default="1", nullable=False),
        sa.Column("plan", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("undoes_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "CASE WHEN jsonb_typeof(operations) = 'array' THEN jsonb_array_length(operations) <= 100 AND octet_length(operations::text) <= 65536 ELSE false END",
            name="pikit_proposal_operations",
        ),
        sa.ForeignKeyConstraint(
            ["undoes_id"], ["pikit_proposal.id"], ondelete="set null"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "number", name="pikit_proposal_number"),
        if_not_exists=True,
    )
    op.create_index(
        "pikit_proposal_list",
        "pikit_proposal",
        ["guild_id", "status", "number"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "pikit_proposal_undoes",
        "pikit_proposal",
        ["undoes_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "pikit_snapshot",
        sa.Column("guild_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("schema", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "taken_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("guild_id"),
        if_not_exists=True,
    )
    op.create_table(
        "pikit_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("proposal_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_name", sa.String(length=100), nullable=False),
        sa.Column("type", sa.String(length=10), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("path", sa.String(length=80), nullable=False),
        sa.Column("before", sa.String(length=100), nullable=False),
        sa.Column("after", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["pikit_proposal.id"], ondelete="set null"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_pikit_history_proposal_id"),
        "pikit_history",
        ["proposal_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "pikit_history_list",
        "pikit_history",
        ["guild_id", "id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "pikit_request",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("proposal_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("edit", sa.Integer(), nullable=True),
        sa.Column(
            "status", sa.String(length=10), server_default="pending", nullable=False
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.String(length=30), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["pikit_proposal.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_pikit_request_guild_id"),
        "pikit_request",
        ["guild_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_pikit_request_proposal_id"),
        "pikit_request",
        ["proposal_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "pikit_revision",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("proposal_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("schema", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column(
            "operations", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "CASE WHEN jsonb_typeof(operations) = 'array' THEN jsonb_array_length(operations) <= 100 AND octet_length(operations::text) <= 65536 ELSE false END",
            name="pikit_revision_operations",
        ),
        sa.CheckConstraint("number BETWEEN 1 AND 50", name="pikit_revision_limit"),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["pikit_proposal.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", "number", name="pikit_revision_number"),
        if_not_exists=True,
    )
    op.create_table(
        "pikit_run",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("proposal_id", sa.BigInteger(), nullable=False),
        sa.Column("revision_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_name", sa.String(length=100), nullable=False),
        sa.Column(
            "status", sa.String(length=10), server_default="running", nullable=False
        ),
        sa.Column("error", sa.String(length=30), nullable=True),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["pikit_proposal.id"], ondelete="cascade"
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"], ["pikit_revision.id"], ondelete="cascade"
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_pikit_run_proposal_id"),
        "pikit_run",
        ["proposal_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "pikit_run_running",
        "pikit_run",
        ["guild_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
        if_not_exists=True,
    )
    op.create_table(
        "pikit_step",
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("operation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status", sa.String(length=10), server_default="pending", nullable=False
        ),
        sa.Column("error", sa.String(length=30), nullable=True),
        sa.Column("result", sa.String(length=100), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["pikit_run.id"], ondelete="cascade"),
        sa.PrimaryKeyConstraint("run_id", "position"),
        if_not_exists=True,
    )
    op.execute(_NUMBER_PROPOSAL)
    op.execute("REVOKE ALL ON FUNCTION pikit_number_proposal() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER pikit_number_proposal BEFORE INSERT ON pikit_proposal "
        "FOR EACH ROW EXECUTE FUNCTION pikit_number_proposal()"
    )
    # ``pikit`` is for the pages of the dashboard, and ``pikit_queue`` for what it asks the bot, which
    # is also how it knows that it is done.
    notify_changes(
        "pikit_proposal",
        "pikit",
        columns=["status", "title", "operations", "edit", "plan"],
    )
    notify_changes("pikit_run", "pikit")
    notify_changes("pikit_step", "pikit")
    notify_changes("pikit_snapshot", "pikit", columns=["data"])
    notify_changes("pikit_request", "pikit_queue", columns=["status"])


def downgrade() -> None:
    raise NotImplementedError("Reverting the initial schema would delete all the data.")
