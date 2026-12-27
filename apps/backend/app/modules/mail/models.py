import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import as_utc, utcnow
from app.database.session import Base

# `unsure` is also for what the model could not read: it is shown as such, never hidden.
CATEGORIES = ("reply", "info", "noise", "unsure")
SUMMARY_MAX_LENGTH = 300
REPLY_STATUSES = ("approved", "sending", "sent", "failed", "review")
# Not sent by then, it is not sent: the owner no longer expects it to leave.
APPROVAL_TTL = timedelta(minutes=15)
# Longer than an attempt should take. If one still ends later, `replies.finish` corrects it.
SENDING_MAX = timedelta(minutes=10)


class Mailbox(Base):
    """How far an inbox has been read. The password is never stored."""

    __tablename__ = "mailboxes"
    __table_args__ = (UniqueConstraint("user_id", "account"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    # User name and server: another mailbox starts from its own beginning.
    account: Mapped[str] = mapped_column(String(512))
    # A UID identifies a message only together with the inbox's UIDVALIDITY (RFC 3501).
    # Both are null until the first connection.
    uid_validity: Mapped[int | None] = mapped_column(BigInteger, default=None)
    last_uid: Mapped[int | None] = mapped_column(BigInteger, default=None)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # `auth` or `connection`; null after a check that worked.
    last_error: Mapped[str | None] = mapped_column(String(32), default=None)
    # Why new email is not being sorted, since when, and whether the owner was told. Null: it is.
    sorting_error: Mapped[str | None] = mapped_column(String(32), default=None)
    sorting_error_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    sorting_error_told: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The address replies leave from; null if sending is not set up.
    send_from: Mapped[str | None] = mapped_column(Text, default=None)
    # The older email the owner asked for, in days; null once it is done. See ADR 0015.
    import_days: Mapped[int | None] = mapped_column(Integer, default=None)
    # Of the last import: how many it added, and whether it stopped at the limit.
    import_count: Mapped[int | None] = mapped_column(Integer, default=None)
    import_capped: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Email(Base):
    """A received email. Everything a sender can choose is untrusted: never instructions."""

    __tablename__ = "emails"
    __table_args__ = (
        # The server's own number, not the Message-ID: a sender could repeat someone else's
        # to hide an email.
        UniqueConstraint("mailbox_id", "uid_validity", "uid"),
        Index("ix_emails_user_id_received_at", "user_id", "received_at"),
        CheckConstraint(f"category IN ({', '.join(repr(c) for c in CATEGORIES)})", name="category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("mailboxes.id", ondelete="CASCADE")
    )
    uid_validity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    # When the server received it, not the date the sender wrote.
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    from_name: Mapped[str] = mapped_column(Text)
    from_address: Mapped[str] = mapped_column(Text)
    reply_to: Mapped[str | None] = mapped_column(Text, default=None)
    subject: Mapped[str] = mapped_column(Text)
    message_id: Mapped[str] = mapped_column(Text)
    reference_ids: Mapped[str] = mapped_column(Text)
    # Null once it is erased (see `service.TEXT_KEPT`).
    text: Mapped[str | None] = mapped_column(Text)
    # True if the text or the list of attachments is not complete.
    truncated: Mapped[bool] = mapped_column(Boolean)
    # Names only: attachments are never opened or stored.
    attachments: Mapped[list[str]] = mapped_column(JSON)
    # A newsletter or an automatic notice, by its headers: no model reads it.
    bulk: Mapped[bool] = mapped_column(Boolean)
    # It was already in the inbox when the reading started, and the owner asked for it.
    imported: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # What the model that read it said. Null until then, and for ever if it is bulk.
    category: Mapped[str | None] = mapped_column(String(16), default=None)
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Written by a model that read a stranger's text, so as untrusted as that text.
    summary: Mapped[str | None] = mapped_column(String(SUMMARY_MAX_LENGTH), default=None)
    triage_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # CIELITH already proposed a draft, or could not: it does not insist.
    draft_tried: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Draft(Base):
    """The reply the owner is preparing. One for each email; sending it needs their approval.

    It is erased with the text of the email: it can quote it. See `service.TEXT_KEPT`.
    """

    __tablename__ = "email_drafts"
    __table_args__ = (UniqueConstraint("email_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("emails.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    # CIELITH wrote it without being asked, and the owner has not changed it.
    proposed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class DraftFile(Base):
    """A file the owner adds to a reply. See `files`."""

    __tablename__ = "email_draft_files"
    __table_args__ = (
        Index("ix_email_draft_files_email_id", "email_id"),
        Index("ix_email_draft_files_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("emails.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    # Megabytes: loaded only when something reads it.
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Reply(Base):
    """A reply the owner approved, with exactly what they saw. See `replies`."""

    __tablename__ = "email_replies"
    __table_args__ = (
        CheckConstraint(f"status IN ({', '.join(repr(s) for s in REPLY_STATUSES)})", name="status"),
        Index("ix_email_replies_email_id", "email_id"),
        Index("ix_email_replies_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("emails.id", ondelete="CASCADE"))
    sender: Mapped[str] = mapped_column(Text)
    recipient: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    # Null once it is erased, like the text of the email.
    text: Mapped[str | None] = mapped_column(Text)
    # `id`, `name`, `size` and `sha256` of each file; the content is not kept after sending.
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, server_default="[]")
    args_hash: Mapped[str] = mapped_column(String(64))
    message_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="approved")
    # Why it was not sent: `auth`, `connection`, `rejected`, `expired` or `files`.
    error: Mapped[str | None] = mapped_column(String(16), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When `status` changed.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    @property
    def state(self) -> tuple[str, str | None]:
        """Status and error, also right when no process is running to write them down."""
        age = utcnow() - as_utc(self.updated_at)
        if self.status == "approved" and age >= APPROVAL_TTL:
            return "failed", "expired"
        if self.status == "sending" and age >= SENDING_MAX:
            return "review", None
        return self.status, self.error
