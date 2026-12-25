"""changes of any type, and not only names

Revision ID: 7c1e5a90d442
Revises: 213b8e2cb001
Create Date: 2026-12-25 19:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7c1e5a90d442"
down_revision: str | tuple[str, ...] | None = "213b8e2cb001"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    for table, column in (
        ("pikit_step", "result"),
        ("pikit_history", "before"),
        ("pikit_history", "after"),
    ):
        op.alter_column(
            table,
            column,
            existing_type=sa.String(length=100),
            type_=_JSON,
            postgresql_using=f'to_jsonb("{column}")',
        )
    op.add_column("pikit_step", sa.Column("before", _JSON, nullable=True))
    op.add_column(
        "pikit_history",
        sa.Column("names", _JSON, server_default="{}", nullable=False),
    )
    op.add_column(
        "pikit_request",
        sa.Column("confirmed", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("The values that are not names would be lost.")
