"""talk model

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-26

The model that answers when the owner talks. Both empty: the one of the chat.
"""

import sqlalchemy as sa

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_settings", sa.Column("talk_provider", sa.String(32), nullable=True))
    op.add_column("ai_settings", sa.Column("talk_model", sa.String(100), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_settings", "talk_model")
    op.drop_column("ai_settings", "talk_provider")
