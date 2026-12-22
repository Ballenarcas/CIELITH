"""mail triage

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-22

What the model that reads an email said about it (ADR 0012).
"""

import sqlalchemy as sa

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_CHECK = "ck_emails_category"


def upgrade() -> None:
    with op.batch_alter_table("emails") as batch:
        batch.add_column(sa.Column("category", sa.String(length=16), nullable=True))
        batch.add_column(
            sa.Column("urgent", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("summary", sa.String(length=300), nullable=True))
        batch.add_column(
            sa.Column("triage_attempts", sa.Integer(), nullable=False, server_default="0")
        )
        batch.create_check_constraint(
            op.f(_CHECK), "category IN ('reply', 'info', 'noise', 'unsure')"
        )


def downgrade() -> None:
    with op.batch_alter_table("emails") as batch:
        batch.drop_constraint(op.f(_CHECK), type_="check")
        for column in ("category", "urgent", "summary", "triage_attempts"):
            batch.drop_column(column)
