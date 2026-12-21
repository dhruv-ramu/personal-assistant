"""Widen idempotency_records.scope: device id + route with path ids can exceed 80 chars.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "idempotency_records",
        "scope",
        type_=sa.String(200),
        existing_type=sa.String(80),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "idempotency_records",
        "scope",
        type_=sa.String(80),
        existing_type=sa.String(200),
        existing_nullable=False,
    )
