"""daily briefing

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-25

The time of the daily briefing, chosen by the owner, and when the next one is due.
"""

import sqlalchemy as sa

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_settings", sa.Column("briefing_at", sa.Time(), nullable=True))
    op.add_column(
        "user_settings", sa.Column("briefing_next", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("user_settings", "briefing_next")
    op.drop_column("user_settings", "briefing_at")
