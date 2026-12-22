import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base

# `unsure` is also for what the model could not read: it is shown as such, never hidden.
CATEGORIES = ("reply", "info", "noise", "unsure")
SUMMARY_MAX_LENGTH = 300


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
    # What the model that read it said. Null until then, and for ever if it is bulk.
    category: Mapped[str | None] = mapped_column(String(16), default=None)
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Written by a model that read a stranger's text, so as untrusted as that text.
    summary: Mapped[str | None] = mapped_column(String(SUMMARY_MAX_LENGTH), default=None)
    triage_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Draft(Base):
    """The reply the owner is preparing. One for each email, and nothing sends it yet."""

    __tablename__ = "email_drafts"
    __table_args__ = (UniqueConstraint("email_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("emails.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
