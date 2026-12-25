"""dictation

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-26

Whether the owner lets their voice be sent to be turned into text. Off until they say so.
"""

import sqlalchemy as sa

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_settings",
        sa.Column("dictation_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("ai_settings", "dictation_enabled")
