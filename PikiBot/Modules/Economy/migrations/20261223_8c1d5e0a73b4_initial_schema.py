"""initial schema

Revision ID: 8c1d5e0a73b4
Revises:
Create Date: 2026-12-23 16:23:33.664000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8c1d5e0a73b4"
down_revision: str | tuple[str, ...] | None = None
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "eco_country",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("government_type", sa.String(length=16), nullable=False),
        sa.Column(
            "representative_citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("term_end_cycle", sa.Integer(), nullable=True),
        sa.Column("development_points", sa.Integer(), nullable=False),
        sa.Column("cycle_seconds", sa.Integer(), nullable=False),
        sa.Column("cycle_epoch", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("government_type IN ('appointed','elected')"),
        sa.CheckConstraint("development_points >= 0"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id"),
        sa.UniqueConstraint("name"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_good_category",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_milestone_type",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_operation",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=128), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "meta",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_project_type",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("cost_major", sa.BigInteger(), nullable=False),
        sa.Column("cost_points", sa.Integer(), nullable=False),
        sa.Column("duration_cycles", sa.Integer(), nullable=False),
        sa.Column("production_bonus", sa.Integer(), nullable=False),
        sa.Column("freight_discount", sa.Integer(), nullable=False),
        sa.Column("trade_enabled", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_rule_def",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=48), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("description", sa.String(length=160), nullable=False),
        sa.Column(
            "default_value",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "min_value",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "max_value",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_sector",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("cost_points", sa.Integer(), nullable=False),
        sa.Column("starter", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_citizen",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("discord_id", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "discord_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_citizen_country_id"),
        "eco_citizen",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_citizen_discord_id"),
        "eco_citizen",
        ["discord_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_currency",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=4), nullable=False),
        sa.Column("decimals", sa.Integer(), nullable=False),
        sa.Column("reference_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("rate_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("decimals BETWEEN 0 AND 4 AND reference_rate > 0"),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
        sa.UniqueConstraint("country_id"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_cycle_state",
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("last_processed_cycle", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("country_id"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_fraud_flag",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("reviewed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_fraud_flag_country_id"),
        "eco_fraud_flag",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_good",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column(
            "category_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("ref_price", sa.Numeric(precision=24, scale=6), nullable=False),
        sa.Column("basket_weight", sa.Integer(), nullable=False),
        sa.CheckConstraint("ref_price > 0 AND basket_weight >= 0"),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["eco_good_category.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_good_category_id"),
        "eco_good",
        ["category_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_good_sector_id"),
        "eco_good",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_milestone_claim",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "milestone_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["milestone_id"],
            ["eco_milestone_type.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "milestone_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_milestone_claim_country_id"),
        "eco_milestone_claim",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_milestone_claim_milestone_id"),
        "eco_milestone_claim",
        ["milestone_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_policy",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "definition",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("valid_from_cycle", sa.Integer(), nullable=True),
        sa.Column("valid_until_cycle", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "name"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_policy_country_id"),
        "eco_policy",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_policy_scope"),
        "eco_policy",
        ["scope"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_project",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "project_type_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("started_cycle", sa.Integer(), nullable=False),
        sa.Column("finish_cycle", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_type_id"],
            ["eco_project_type.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "project_type_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_project_country_id"),
        "eco_project",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_project_project_type_id"),
        "eco_project",
        ["project_type_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_proposal",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=80), nullable=False),
        sa.Column("proposer_discord_id", sa.BigInteger(), nullable=False),
        sa.Column("ends_cycle", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_proposal_country_id"),
        "eco_proposal",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_proposal_status"),
        "eco_proposal",
        ["status"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_recipe",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_recipe_sector_id"),
        "eco_recipe",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_rule",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "rule_def_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "value",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["rule_def_id"],
            ["eco_rule_def.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "rule_def_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_rule_country_id"),
        "eco_rule",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_rule_rule_def_id"),
        "eco_rule",
        ["rule_def_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_rule_change",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "rule_def_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "old",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "new",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("via", sa.String(length=16), nullable=False),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["rule_def_id"],
            ["eco_rule_def.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_rule_change_country_id"),
        "eco_rule_change",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_rule_change_rule_def_id"),
        "eco_rule_change",
        ["rule_def_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_sector_requirement",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "requires_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.CheckConstraint("sector_id <> requires_id"),
        sa.ForeignKeyConstraint(
            ["requires_id"],
            ["eco_sector.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sector_id", "requires_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_sector_requirement_requires_id"),
        "eco_sector_requirement",
        ["requires_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_sector_requirement_sector_id"),
        "eco_sector_requirement",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_sector_unlock",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "sector_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_sector_unlock_country_id"),
        "eco_sector_unlock",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_sector_unlock_sector_id"),
        "eco_sector_unlock",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_stat_snapshot",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column(
            "data",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "cycle"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_stat_snapshot_country_id"),
        "eco_stat_snapshot",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_account",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "currency_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("balance", sa.BigInteger(), nullable=False),
        sa.Column("allow_negative", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "(kind = 'citizen' AND citizen_id IS NOT NULL AND company_id IS NULL) OR (kind = 'company' AND company_id IS NOT NULL AND citizen_id IS NULL) OR (kind IN ('treasury','bank','clearing') AND citizen_id IS NULL AND company_id IS NULL)"
        ),
        sa.CheckConstraint("balance >= 0 OR allow_negative"),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["currency_id"],
            ["eco_currency.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("citizen_id"),
        sa.UniqueConstraint("company_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_account_country_id"),
        "eco_account",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_account_currency_id"),
        "eco_account",
        ["currency_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "uq_eco_account_system",
        "eco_account",
        ["kind", "currency_id"],
        unique=True,
        postgresql_where=sa.text("kind IN ('treasury','bank','clearing')"),
        sqlite_where=sa.text("kind IN ('treasury','bank','clearing')"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_company",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("company_type", sa.String(length=16), nullable=False),
        sa.Column(
            "owner_citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("company_type IN ('private','public','cooperative')"),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["owner_citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_id", "name"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_company_country_id"),
        "eco_company",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_company_owner_citizen_id"),
        "eco_company",
        ["owner_citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_company_sector_id"),
        "eco_company",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_election",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("start_cycle", sa.Integer(), nullable=False),
        sa.Column("ends_cycle", sa.Integer(), nullable=False),
        sa.Column(
            "winner_citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["winner_citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_election_country_id"),
        "eco_election",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_election_status"),
        "eco_election",
        ["status"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_election_winner_citizen_id"),
        "eco_election",
        ["winner_citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_loan",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "currency_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("principal", sa.BigInteger(), nullable=False),
        sa.Column("outstanding", sa.BigInteger(), nullable=False),
        sa.Column("rate", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("installments", sa.Integer(), nullable=False),
        sa.Column("paid_installments", sa.Integer(), nullable=False),
        sa.Column("missed", sa.Integer(), nullable=False),
        sa.Column("total_missed", sa.Integer(), nullable=False),
        sa.Column("restructured", sa.Integer(), nullable=False),
        sa.Column("interest_paid", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("created_cycle", sa.Integer(), nullable=False),
        sa.Column("next_due_cycle", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('active','repaid','defaulted')"),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["currency_id"],
            ["eco_currency.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_loan_country_id"),
        "eco_loan",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_loan_currency_id"),
        "eco_loan",
        ["currency_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_loan_status"),
        "eco_loan",
        ["status"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_policy_application",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "operation_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "policy_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column(
            "outcome",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["eco_operation.id"],
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["eco_policy.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_policy_application_operation_id"),
        "eco_policy_application",
        ["operation_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_policy_application_policy_id"),
        "eco_policy_application",
        ["policy_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_policy_version",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "policy_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "definition",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["eco_policy.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("policy_id", "version"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_policy_version_policy_id"),
        "eco_policy_version",
        ["policy_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_proposal_vote",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "proposal_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("approve", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["eco_proposal.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", "citizen_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_proposal_vote_citizen_id"),
        "eco_proposal_vote",
        ["citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_proposal_vote_proposal_id"),
        "eco_proposal_vote",
        ["proposal_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_recipe_item",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "recipe_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "good_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=6), nullable=False),
        sa.CheckConstraint("quantity > 0 AND role IN ('input','output')"),
        sa.ForeignKeyConstraint(
            ["good_id"],
            ["eco_good.id"],
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["eco_recipe.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("recipe_id", "good_id", "role"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_recipe_item_good_id"),
        "eco_recipe_item",
        ["good_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_recipe_item_recipe_id"),
        "eco_recipe_item",
        ["recipe_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_work_cooldown",
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("last_worked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cooldown_seconds", sa.Integer(), nullable=False),
        sa.CheckConstraint("cooldown_seconds >= 0"),
        sa.ForeignKeyConstraint(["citizen_id"], ["eco_citizen.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["country_id"], ["eco_country.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("country_id", "citizen_id"),
        if_not_exists=True,
    )
    op.create_table(
        "eco_candidate",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "election_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["election_id"],
            ["eco_election.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("election_id", "citizen_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_candidate_citizen_id"),
        "eco_candidate",
        ["citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_candidate_election_id"),
        "eco_candidate",
        ["election_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_cogs",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_cogs_company_id"),
        "eco_cogs",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_cogs_cycle"),
        "eco_cogs",
        ["cycle"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_company_period",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("gross_income", sa.BigInteger(), nullable=False),
        sa.Column("costs", sa.BigInteger(), nullable=False),
        sa.Column("profit", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "cycle"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_company_period_company_id"),
        "eco_company_period",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_employment",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("wage", sa.BigInteger(), nullable=False),
        sa.Column("shifts_required", sa.Integer(), nullable=False),
        sa.Column("hours_per_shift", sa.Integer(), nullable=False),
        sa.Column("started_cycle", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("missed_payments", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "citizen_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_employment_citizen_id"),
        "eco_employment",
        ["citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_employment_company_id"),
        "eco_employment",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_inventory",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "good_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("cost_total", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("(citizen_id IS NULL) <> (company_id IS NULL)"),
        sa.CheckConstraint("quantity >= 0"),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.ForeignKeyConstraint(
            ["good_id"],
            ["eco_good.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("citizen_id", "good_id"),
        sa.UniqueConstraint("company_id", "good_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_inventory_citizen_id"),
        "eco_inventory",
        ["citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_inventory_company_id"),
        "eco_inventory",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_inventory_good_id"),
        "eco_inventory",
        ["good_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_job_offer",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=48), nullable=False),
        sa.Column("wage", sa.BigInteger(), nullable=False),
        sa.Column("shifts_per_cycle", sa.Integer(), nullable=False),
        sa.Column("hours_per_shift", sa.Integer(), nullable=False),
        sa.Column("slots", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "wage > 0 AND slots >= 0 AND shifts_per_cycle >= 1 AND hours_per_shift >= 1"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_job_offer_company_id"),
        "eco_job_offer",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_ledger_entry",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "operation_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column(
            "currency_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "from_account_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "to_account_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("ref_type", sa.String(length=24), nullable=True),
        sa.Column("ref_id", sa.BigInteger(), nullable=True),
        sa.Column("memo", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0"),
        sa.ForeignKeyConstraint(
            ["currency_id"],
            ["eco_currency.id"],
        ),
        sa.ForeignKeyConstraint(
            ["from_account_id"],
            ["eco_account.id"],
        ),
        sa.ForeignKeyConstraint(
            ["operation_id"],
            ["eco_operation.id"],
        ),
        sa.ForeignKeyConstraint(
            ["to_account_id"],
            ["eco_account.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_eco_entry_kind_time",
        "eco_ledger_entry",
        ["kind", "created_at"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_created_at"),
        "eco_ledger_entry",
        ["created_at"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_currency_id"),
        "eco_ledger_entry",
        ["currency_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_from_account_id"),
        "eco_ledger_entry",
        ["from_account_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_kind"),
        "eco_ledger_entry",
        ["kind"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_operation_id"),
        "eco_ledger_entry",
        ["operation_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ledger_entry_to_account_id"),
        "eco_ledger_entry",
        ["to_account_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_license",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "sector_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("granted_by", sa.BigInteger(), nullable=False),
        sa.Column("expires_cycle", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["sector_id"],
            ["eco_sector.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "sector_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_license_company_id"),
        "eco_license",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_license_country_id"),
        "eco_license",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_license_sector_id"),
        "eco_license",
        ["sector_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_offer",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "seller_citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "seller_company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "good_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("cost_total", sa.BigInteger(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("international", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('open','closed','cancelled')"),
        sa.CheckConstraint(
            "(seller_citizen_id IS NULL) <> (seller_company_id IS NULL)"
        ),
        sa.CheckConstraint("quantity >= 0 AND unit_price > 0"),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["good_id"],
            ["eco_good.id"],
        ),
        sa.ForeignKeyConstraint(
            ["seller_citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["seller_company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_offer_country_id"),
        "eco_offer",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_offer_good_id"),
        "eco_offer",
        ["good_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_offer_seller_citizen_id"),
        "eco_offer",
        ["seller_citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_offer_seller_company_id"),
        "eco_offer",
        ["seller_company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_offer_status"),
        "eco_offer",
        ["status"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_production_run",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "recipe_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("runs", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["eco_recipe.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_production_run_company_id"),
        "eco_production_run",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_production_run_cycle"),
        "eco_production_run",
        ["cycle"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_production_run_recipe_id"),
        "eco_production_run",
        ["recipe_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_share",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "company_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity >= 0"),
        sa.ForeignKeyConstraint(
            ["citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["eco_company.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "citizen_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_share_citizen_id"),
        "eco_share",
        ["citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_share_company_id"),
        "eco_share",
        ["company_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_trade_log",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "country_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column(
            "good_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("unit_price", sa.BigInteger(), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column(
            "buyer_account_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "seller_account_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope IN ('domestic','export','import')"),
        sa.ForeignKeyConstraint(
            ["buyer_account_id"],
            ["eco_account.id"],
        ),
        sa.ForeignKeyConstraint(
            ["country_id"],
            ["eco_country.id"],
        ),
        sa.ForeignKeyConstraint(
            ["good_id"],
            ["eco_good.id"],
        ),
        sa.ForeignKeyConstraint(
            ["seller_account_id"],
            ["eco_account.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_trade_log_buyer_account_id"),
        "eco_trade_log",
        ["buyer_account_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_trade_log_country_id"),
        "eco_trade_log",
        ["country_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_trade_log_cycle"),
        "eco_trade_log",
        ["cycle"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_trade_log_good_id"),
        "eco_trade_log",
        ["good_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_trade_log_seller_account_id"),
        "eco_trade_log",
        ["seller_account_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_ballot",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "election_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "voter_citizen_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "candidate_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["eco_candidate.id"],
        ),
        sa.ForeignKeyConstraint(
            ["election_id"],
            ["eco_election.id"],
        ),
        sa.ForeignKeyConstraint(
            ["voter_citizen_id"],
            ["eco_citizen.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("election_id", "voter_citizen_id"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ballot_candidate_id"),
        "eco_ballot",
        ["candidate_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ballot_election_id"),
        "eco_ballot",
        ["election_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_ballot_voter_citizen_id"),
        "eco_ballot",
        ["voter_citizen_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "eco_shift",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column(
            "employment_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("cycle", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("hours", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["employment_id"],
            ["eco_employment.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("employment_id", "cycle", "seq"),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_eco_shift_employment_id"),
        "eco_shift",
        ["employment_id"],
        unique=False,
        if_not_exists=True,
    )

    # These tables reference each other, so the keys can only be added once they all exist.
    inspector = sa.inspect(op.get_bind())
    for name, table, target, column in (
        (
            "fk_eco_country_representative",
            "eco_country",
            "eco_citizen",
            "representative_citizen_id",
        ),
        ("fk_eco_account_company", "eco_account", "eco_company", "company_id"),
    ):
        if name not in {key["name"] for key in inspector.get_foreign_keys(table)}:
            op.create_foreign_key(name, table, target, [column], ["id"])


def downgrade() -> None:
    raise NotImplementedError("Reverting the initial schema would delete all the data.")
