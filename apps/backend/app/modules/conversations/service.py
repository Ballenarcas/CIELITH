import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.database.query import contains
from app.modules.conversations.errors import ConversationNotFoundError
from app.modules.conversations.models import DEFAULT_TITLE, Conversation, Message
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

_AUTO_TITLE_LENGTH = 60


def list_conversations(
    db: Session, user: User, *, search: str | None = None, limit: int, offset: int
) -> tuple[list[Conversation], int]:
    """One page of the user's conversations (most recently active first) and the total."""
    stmt = scope_to_owner(select(Conversation), Conversation.user_id, user)
    if search:
        stmt = stmt.where(contains(Conversation.title, search))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = (
        stmt.order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(page)), total


def get_conversation(db: Session, user: User, conversation_id: uuid.UUID) -> Conversation:
    stmt = scope_to_owner(select(Conversation), Conversation.user_id, user).where(
        Conversation.id == conversation_id
    )
    conversation: Conversation | None = db.scalar(stmt)
    if conversation is None:
        raise ConversationNotFoundError()
    return conversation


def create_conversation(db: Session, user: User, *, title: str | None = None) -> Conversation:
    conversation = Conversation(user_id=user.id, title=title or DEFAULT_TITLE)
    db.add(conversation)
    db.flush()
    return conversation


def rename_conversation(
    db: Session, user: User, conversation_id: uuid.UUID, title: str
) -> Conversation:
    conversation = get_conversation(db, user, conversation_id)
    conversation.title = title
    db.flush()
    return conversation


def delete_conversation(db: Session, user: User, conversation_id: uuid.UUID) -> None:
    """Delete a conversation and its messages. Usage records are kept, unlinked."""
    db.delete(get_conversation(db, user, conversation_id))
    db.flush()


def list_messages(
    db: Session, user: User, conversation_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[Message], int]:
    """One page of a conversation's messages, newest first, and the total."""
    conversation = get_conversation(db, user, conversation_id)  # ownership check
    stmt = select(Message).where(Message.conversation_id == conversation.id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = stmt.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit).offset(offset)
    return list(db.scalars(page)), total


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive values for DateTime(timezone=True); they are stored as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def next_timestamp(db: Session, conversation_id: uuid.UUID, model: Any = Message) -> datetime:
    """A `created_at` strictly after every row of `model` already in the conversation.

    `model` is any table with `conversation_id` and `created_at`: messages or actions.

    The conversation row is locked first (SELECT ... FOR UPDATE, held until the caller's
    transaction ends), so two writers to one conversation cannot read the same last value.
    The wall clock is used whenever it has moved past the last row; on a tie or a clock
    that went back, the last value plus one microsecond keeps the order strict.
    """
    db.execute(select(Conversation.id).where(Conversation.id == conversation_id).with_for_update())
    last = db.scalar(
        select(func.max(model.created_at)).where(model.conversation_id == conversation_id)
    )
    now = _as_utc(utcnow())
    if last is None:
        return now
    last = _as_utc(last)
    return now if now > last else last + timedelta(microseconds=1)


def add_message(
    db: Session,
    conversation: Conversation,
    *,
    role: str,
    content: str,
    status: str = "completed",
    spoken: bool = False,
) -> Message:
    """Append a message to a conversation the caller has already authorized.

    Its `created_at` is strictly after the conversation's previous message, so the message
    list and the history sent to a provider always have a well-defined order.
    """
    created_at = next_timestamp(db, conversation.id)
    message = Message(
        conversation_id=conversation.id,
        role=role,
        content=content,
        status=status,
        spoken=spoken,
        created_at=created_at,
    )
    db.add(message)
    conversation.updated_at = created_at
    if role == "user" and conversation.title == DEFAULT_TITLE:
        # Name an untitled conversation after its first question.
        first_line = content.strip().splitlines()[0].strip()
        conversation.title = first_line[:_AUTO_TITLE_LENGTH] or DEFAULT_TITLE
    db.flush()
    return message
