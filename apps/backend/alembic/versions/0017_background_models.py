"""background models

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-22

The model for work nobody is watching and its daily limit (ADR 0012), and what lets two
processes share one budget: the reservation of the chat, and which usage was in the background.
"""

import sqlalchemy as sa

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

_CHECK = "ck_ai_settings_background_daily_positive"
_COLUMNS = (
    "background_provider",
    "background_model",
    "background_daily_eur",
    "chat_reserved_eur",
    "chat_reserved_until",
)


def upgrade() -> None:
    with op.batch_alter_table("ai_settings") as batch:
        batch.add_column(sa.Column("background_provider", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("background_model", sa.String(length=100), nullable=True))
        batch.add_column(
            sa.Column(
                "background_daily_eur", sa.Numeric(6, 2), nullable=False, server_default="0.10"
            )
        )
        batch.add_column(sa.Column("chat_reserved_eur", sa.Numeric(12, 6), nullable=True))
        batch.add_column(
            sa.Column("chat_reserved_until", sa.DateTime(timezone=True), nullable=True)
        )
        batch.create_check_constraint(op.f(_CHECK), "background_daily_eur > 0")
    op.add_column(
        "usage_records",
        sa.Column("background", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("usage_records", "background")
    with op.batch_alter_table("ai_settings") as batch:
        batch.drop_constraint(op.f(_CHECK), type_="check")
        for column in _COLUMNS:
            batch.drop_column(column)
