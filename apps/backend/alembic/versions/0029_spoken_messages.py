"""spoken messages

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-26

A message that nobody read before it was sent. It marks its turn as external content, and
"calendar+email+voice" needs more room than the mark had.
"""

import sqlalchemy as sa

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("spoken", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    for table in ("audit_log", "approvals"):
        op.alter_column(table, "provenance", type_=sa.String(32), existing_type=sa.String(16))


def downgrade() -> None:
    # `provenance` stays wide: a long mark would not fit, and the audit log is never rewritten.
    op.drop_column("messages", "spoken")
