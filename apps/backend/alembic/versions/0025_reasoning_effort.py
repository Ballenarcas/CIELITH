"""reasoning effort

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-24

How much the chat model thinks, chosen by the owner.
"""

import sqlalchemy as sa

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_settings", sa.Column("reasoning_effort", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_settings", "reasoning_effort")
