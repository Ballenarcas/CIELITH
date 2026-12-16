"""user_settings defaults: es-ES / Europe/Madrid

Only the column defaults for NEW rows change. Existing rows are deliberately
left untouched so values a user already has are never overwritten.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-08
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("user_settings", "timezone", server_default=sa.text("'Europe/Madrid'"))
    op.alter_column("user_settings", "locale", server_default=sa.text("'es-ES'"))


def downgrade() -> None:
    op.alter_column("user_settings", "timezone", server_default=sa.text("'UTC'"))
    op.alter_column("user_settings", "locale", server_default=sa.text("'en'"))
