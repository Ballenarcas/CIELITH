"""what v0.11.0 keeps

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-27

Devices that outlive their session, where a notice leads, why new email is not being sorted,
drafts that CIELITH proposes and notices before the events of the calendar.
"""

import sqlalchemy as sa

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

_SESSION_KEY = "fk_push_devices_session_id_sessions"


def _session_key(ondelete: str) -> None:
    op.drop_constraint(_SESSION_KEY, "push_devices", type_="foreignkey")
    op.create_foreign_key(
        _SESSION_KEY, "push_devices", "sessions", ["session_id"], ["id"], ondelete=ondelete
    )


def upgrade() -> None:
    op.alter_column("push_devices", "session_id", existing_type=sa.Uuid(), nullable=True)
    _session_key("SET NULL")
    op.add_column("notifications", sa.Column("link", sa.String(100), nullable=True))
    op.add_column("mailboxes", sa.Column("sorting_error", sa.String(32), nullable=True))
    op.add_column(
        "mailboxes", sa.Column("sorting_error_since", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "mailboxes",
        sa.Column("sorting_error_told", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "emails",
        sa.Column("draft_tried", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "email_drafts",
        sa.Column("proposed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "ai_settings",
        sa.Column("auto_draft", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "user_settings",
        sa.Column("event_notice_minutes", sa.Integer(), server_default="15", nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_user_settings_event_notice"), "user_settings", "event_notice_minutes > 0"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_user_settings_event_notice"), "user_settings", type_="check")
    op.drop_column("user_settings", "event_notice_minutes")
    op.drop_column("ai_settings", "auto_draft")
    op.drop_column("email_drafts", "proposed")
    op.drop_column("emails", "draft_tried")
    op.drop_column("mailboxes", "sorting_error_told")
    op.drop_column("mailboxes", "sorting_error_since")
    op.drop_column("mailboxes", "sorting_error")
    op.drop_column("notifications", "link")
    # A device without a session cannot be kept: before, each one had its own.
    op.execute("DELETE FROM push_devices WHERE session_id IS NULL")
    _session_key("CASCADE")
    op.alter_column("push_devices", "session_id", existing_type=sa.Uuid(), nullable=False)
