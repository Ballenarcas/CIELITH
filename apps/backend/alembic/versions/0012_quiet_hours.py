"""quiet hours

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-20
"""

import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_settings", sa.Column("quiet_start", sa.Time(), nullable=True))
    op.add_column("user_settings", sa.Column("quiet_end", sa.Time(), nullable=True))
    op.create_check_constraint(
        op.f("ck_user_settings_quiet_hours"),
        "user_settings",
        "(quiet_start IS NULL) = (quiet_end IS NULL) AND quiet_start <> quiet_end",
    )
    op.add_column(
        "jobs", sa.Column("urgent", sa.Boolean(), server_default=sa.false(), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("jobs", "urgent")
    op.drop_constraint(op.f("ck_user_settings_quiet_hours"), "user_settings", type_="check")
    op.drop_column("user_settings", "quiet_end")
    op.drop_column("user_settings", "quiet_start")
