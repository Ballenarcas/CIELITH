import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base

MIN_OUTPUT_TOKENS = 256
MAX_OUTPUT_TOKENS = 32_000
MIN_BUDGET_EUR = Decimal("1")
MAX_BUDGET_EUR = Decimal("500")
DEFAULT_BACKGROUND_DAILY_EUR = Decimal("0.10")
MIN_BACKGROUND_DAILY_EUR = Decimal("0.01")
MAX_BACKGROUND_DAILY_EUR = Decimal("5")
# It is sent, and paid for, with every message.
PERSONALITY_MAX_LENGTH = 4_000
PRONUNCIATION_MAX_LENGTH = 2_000

USAGE_STATUSES = ("completed", "truncated", "interrupted", "error")
USAGE_SOURCES = ("provider", "estimated")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class AiSettings(Base):
    """The user's assistant preferences. One row per user, created lazily from env defaults.

    API keys are never stored here: they stay in the server environment.
    """

    __tablename__ = "ai_settings"
    __table_args__ = (
        CheckConstraint("monthly_budget_eur > 0", name="budget_positive"),
        CheckConstraint(
            f"max_output_tokens BETWEEN {MIN_OUTPUT_TOKENS} AND {MAX_OUTPUT_TOKENS}",
            name="max_output_tokens_range",
        ),
        CheckConstraint("background_daily_eur > 0", name="background_daily_positive"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    # How much the chat model thinks. Null: the default of that model in the catalog.
    reasoning_effort: Mapped[str | None] = mapped_column(String(16), default=None)
    monthly_budget_eur: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    # When true, requests that would exceed the monthly budget are refused.
    hard_limit_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    max_output_tokens: Mapped[int] = mapped_column(Integer)
    # The model for work nobody is watching, and what it may spend a day (ADR 0012). Until the
    # owner chooses one, there is no such work.
    background_provider: Mapped[str | None] = mapped_column(String(32), default=None)
    background_model: Mapped[str | None] = mapped_column(String(100), default=None)
    # Writes the drafts and looks again at what the model above could not sort (ADR 0007).
    # Null: that same model.
    writer_provider: Mapped[str | None] = mapped_column(String(32), default=None)
    writer_model: Mapped[str | None] = mapped_column(String(100), default=None)
    # Prepares a draft for each email that needs a reply, within the daily limit (ADR 0022).
    auto_draft: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Answers when the owner talks. Both null: the model of the chat.
    talk_provider: Mapped[str | None] = mapped_column(String(32), default=None)
    talk_model: Mapped[str | None] = mapped_column(String(100), default=None)
    background_daily_eur: Mapped[Decimal] = mapped_column(
        Numeric(6, 2),
        default=DEFAULT_BACKGROUND_DAILY_EUR,
        server_default=str(DEFAULT_BACKGROUND_DAILY_EUR),
    )
    # Sends what the owner dictates to OpenAI, so it is off until they turn it on (ADR 0018).
    dictation_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # How the assistant speaks in the chat, in the owner's words. Empty: as the prompt says.
    personality: Mapped[str] = mapped_column(Text, default="", server_default="")
    # How the voice says some words, one a line: "word = sound". See `speech.py`.
    pronunciation: Mapped[str] = mapped_column(Text, default="", server_default="")
    # The worst case of the reply being generated in the chat, until its cost is recorded.
    chat_reserved_eur: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), default=None)
    chat_reserved_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class UsageRecord(Base):
    """One provider call: what it used and what it is estimated to have cost.

    Usage outlives the conversation it belongs to (the links are SET NULL), because
    deleting a conversation must not erase money already spent this month.
    """

    __tablename__ = "usage_records"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(USAGE_STATUSES)})", name="status"),
        CheckConstraint(f"usage_source IN ({_in(USAGE_SOURCES)})", name="usage_source"),
        CheckConstraint("input_tokens >= 0 AND output_tokens >= 0", name="tokens_non_negative"),
        CheckConstraint("cost >= 0", name="cost_non_negative"),
        # Monthly aggregation per user.
        Index("ix_usage_records_user_id_created_at", "user_id", "created_at"),
        Index("ix_usage_records_conversation_id", "conversation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="SET NULL"), default=None
    )
    # The assistant message this call produced, if it produced one.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL"), default=None
    )
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    # Parts of `input_tokens` that went through the provider's prompt cache.
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # "provider": counts reported by the provider. "estimated": derived from text length
    # because the provider reported nothing (for example, an interrupted stream).
    usage_source: Mapped[str] = mapped_column(String(16))
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    currency: Mapped[str] = mapped_column(String(3))
    # Prices and exchange rate used for `cost`, so old records stay explainable.
    pricing: Mapped[dict[str, Any]] = mapped_column(JSON)
    duration_ms: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    # Spent while the owner was not asking for anything: it counts for the daily limit.
    background: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


ACTION_ENTITIES = ("task", "memory", "reminder")
ACTION_OPERATIONS = ("create", "update", "delete")


class AssistantAction(Base):
    """One change the assistant made to the user's data, with what was there before.

    Snapshots live only here: they cascade with the conversation, are never logged and
    never returned by the API.
    """

    __tablename__ = "assistant_actions"
    __table_args__ = (
        CheckConstraint(f"entity IN ({_in(ACTION_ENTITIES)})", name="entity"),
        CheckConstraint(f"operation IN ({_in(ACTION_OPERATIONS)})", name="operation"),
        Index("ix_assistant_actions_user_id", "user_id"),
        Index("ix_assistant_actions_conversation_id_created_at", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE")
    )
    # The assistant message of the turn; set when that message is stored.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL"), default=None
    )
    entity: Mapped[str] = mapped_column(String(16))
    # No foreign key: the item may be deleted.
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    operation: Mapped[str] = mapped_column(String(16))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), default=None)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


APPROVAL_STATUSES = ("pending", "approved", "denied", "expired", "failed")


class Approval(Base):
    """A change the assistant asked for that runs only if the owner approves it.

    `args` is exactly what will run, bound by `args_hash`. Like the snapshots of an action,
    it goes away with its conversation; the audit log keeps the hash.
    """

    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(APPROVAL_STATUSES)})", name="status"),
        Index("ix_approvals_user_id", "user_id"),
        Index("ix_approvals_conversation_id_created_at", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="CASCADE")
    )
    # The assistant message of the turn; set when that message is stored.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL"), default=None
    )
    # What approving it did, which can be undone like any other action.
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("assistant_actions.id", ondelete="SET NULL"), default=None
    )
    tool: Mapped[str] = mapped_column(String(64))
    tier: Mapped[str] = mapped_column(String(2))
    # "owner", or what else the turn had read or heard: "calendar", "email", "voice" or several.
    provenance: Mapped[str] = mapped_column(String(32))
    # The name of the item it changes or deletes, as it was when asked; null when it is new.
    label: Mapped[str | None] = mapped_column(Text, default=None)
    args: Mapped[dict[str, Any]] = mapped_column(JSON)
    args_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
