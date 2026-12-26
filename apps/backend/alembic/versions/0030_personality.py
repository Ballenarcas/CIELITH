"""personality

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-26

How the owner wants the assistant to speak and behave. Empty: as it always did.
"""

import sqlalchemy as sa

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_settings", sa.Column("personality", sa.Text(), server_default="", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("ai_settings", "personality")
