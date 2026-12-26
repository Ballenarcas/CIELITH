"""pronunciation

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-26

How the voice says the words that it would read wrong. The written answer does not change.
"""

import sqlalchemy as sa

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_settings", sa.Column("pronunciation", sa.Text(), server_default="", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("ai_settings", "pronunciation")
