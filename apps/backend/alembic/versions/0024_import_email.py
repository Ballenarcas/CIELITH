"""import email

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-24

The older email the owner asks for, and how the last import went (ADR 0015).
"""

import sqlalchemy as sa

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mailboxes", sa.Column("import_days", sa.Integer(), nullable=True))
    op.add_column("mailboxes", sa.Column("import_count", sa.Integer(), nullable=True))
    op.add_column(
        "mailboxes",
        sa.Column("import_capped", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "emails", sa.Column("imported", sa.Boolean(), server_default=sa.false(), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("emails", "imported")
    op.drop_column("mailboxes", "import_capped")
    op.drop_column("mailboxes", "import_count")
    op.drop_column("mailboxes", "import_days")
