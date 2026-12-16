"""memories

Revision ID: 0007
Revises: 0005
Create Date: 2026-11-18

Revision 0006 was never used; do not reuse the number.
"""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("pinned", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(trim(content)) > 0", name=op.f("ck_memories_content_not_blank")
        ),
        sa.CheckConstraint("length(content) <= 2000", name=op.f("ck_memories_content_length")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_memories_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memories")),
    )
    op.create_index("ix_memories_user_id_updated_at", "memories", ["user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_memories_user_id_updated_at", table_name="memories")
    op.drop_table("memories")
