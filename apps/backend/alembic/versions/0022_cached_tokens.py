"""cached tokens

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-24

How much of a call's input was read from or written to the provider's prompt cache (ADR 0007).
"""

import sqlalchemy as sa

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("cache_read_tokens", "cache_write_tokens"):
        op.add_column(
            "usage_records", sa.Column(name, sa.Integer(), server_default="0", nullable=False)
        )


def downgrade() -> None:
    op.drop_column("usage_records", "cache_write_tokens")
    op.drop_column("usage_records", "cache_read_tokens")
