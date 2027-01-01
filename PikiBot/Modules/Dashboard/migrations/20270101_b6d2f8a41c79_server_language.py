"""server language

Revision ID: b6d2f8a41c79
Revises: e47a90c6d5f3
Create Date: 2027-01-01 17:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "b6d2f8a41c79"
down_revision: str | tuple[str, ...] | None = "e47a90c6d5f3"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column(
        "dashboard_settings", sa.Column("language", sa.String(length=10), nullable=True)
    )
    op.create_check_constraint(
        "dashboard_settings_language", "dashboard_settings", "language <> ''"
    )
    # A server can choose only one of them.
    op.alter_column(
        "dashboard_settings",
        "prefix",
        existing_type=sa.String(length=5),
        nullable=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM dashboard_settings WHERE prefix IS NULL")
    op.alter_column(
        "dashboard_settings",
        "prefix",
        existing_type=sa.String(length=5),
        nullable=False,
    )
    op.drop_constraint("dashboard_settings_language", "dashboard_settings")
    op.drop_column("dashboard_settings", "language")
