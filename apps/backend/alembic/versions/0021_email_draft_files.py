"""email draft files

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-22

The files the owner adds to a reply, and which ones each approved reply has (ADR 0012).
"""

import sqlalchemy as sa

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "email_replies", sa.Column("files", sa.JSON(), server_default="[]", nullable=False)
    )
    op.create_table(
        "email_draft_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("email_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_email_draft_files_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["email_id"],
            ["emails.id"],
            name=op.f("fk_email_draft_files_email_id_emails"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_draft_files")),
    )
    op.create_index("ix_email_draft_files_email_id", "email_draft_files", ["email_id"])
    op.create_index("ix_email_draft_files_user_id", "email_draft_files", ["user_id"])


def downgrade() -> None:
    op.drop_table("email_draft_files")
    op.drop_column("email_replies", "files")
