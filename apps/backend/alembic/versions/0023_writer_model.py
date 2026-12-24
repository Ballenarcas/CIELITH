"""writer model

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-24

The model that writes the drafts and looks again at the email the other could not sort (ADR 0007).
"""

import sqlalchemy as sa

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_settings", sa.Column("writer_provider", sa.String(length=32), nullable=True))
    op.add_column("ai_settings", sa.Column("writer_model", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_settings", "writer_model")
    op.drop_column("ai_settings", "writer_provider")
