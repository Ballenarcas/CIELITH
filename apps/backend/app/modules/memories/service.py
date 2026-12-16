import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.query import contains
from app.modules.memories.errors import MemoryNotFoundError
from app.modules.memories.models import Memory
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

UPDATABLE_FIELDS = frozenset({"content", "pinned"})


def list_memories(
    db: Session,
    user: User,
    *,
    search: str | None = None,
    pinned: bool | None = None,
    limit: int,
    offset: int,
) -> tuple[list[Memory], int]:
    """One page of the user's memories (pinned first, then most recently updated) and the total."""
    stmt = scope_to_owner(select(Memory), Memory.user_id, user)
    if pinned is not None:
        stmt = stmt.where(Memory.pinned.is_(pinned))
    if search:
        stmt = stmt.where(contains(Memory.content, search))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = (
        stmt.order_by(Memory.pinned.desc(), Memory.updated_at.desc(), Memory.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(page)), total


def pinned_contents(db: Session, user: User) -> list[str]:
    """The user's pinned memories, most recently updated first, for the assistant's context."""
    stmt = (
        scope_to_owner(select(Memory), Memory.user_id, user)
        .where(Memory.pinned.is_(True))
        .order_by(Memory.updated_at.desc(), Memory.id.desc())
    )
    return [memory.content for memory in db.scalars(stmt)]


def get_memory(db: Session, user: User, memory_id: uuid.UUID) -> Memory:
    stmt = scope_to_owner(select(Memory), Memory.user_id, user).where(Memory.id == memory_id)
    memory: Memory | None = db.scalar(stmt)
    if memory is None:
        raise MemoryNotFoundError()
    return memory


def create_memory(db: Session, user: User, *, content: str, pinned: bool = True) -> Memory:
    memory = Memory(user_id=user.id, content=content, pinned=pinned)
    db.add(memory)
    db.flush()
    return memory


def update_memory(db: Session, user: User, memory_id: uuid.UUID, changes: dict[str, Any]) -> Memory:
    """Apply a partial update. `changes` holds only the fields the client sent."""
    unknown = changes.keys() - UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"Not updatable: {sorted(unknown)}")
    memory = get_memory(db, user, memory_id)
    for field, value in changes.items():
        setattr(memory, field, value)
    db.flush()
    return memory


def delete_memory(db: Session, user: User, memory_id: uuid.UUID) -> None:
    db.delete(get_memory(db, user, memory_id))
    db.flush()


def _stamp(value: datetime) -> str:
    # SQLite hands back naive values that are stored as UTC; snapshots are always aware.
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).isoformat()


def snapshot_memory(memory: Memory) -> dict[str, Any]:
    """Every column that matters for undoing a change to the memory, JSON-safe."""
    return {
        "id": str(memory.id),
        "content": memory.content,
        "pinned": memory.pinned,
        "created_at": _stamp(memory.created_at),
        "updated_at": _stamp(memory.updated_at),
    }


def revert_memory(
    db: Session, user: User, memory_id: uuid.UUID, snapshot: dict[str, Any]
) -> Memory:
    """Put an existing memory's content back; `pinned` stays the user's, `updated_at` refreshes."""
    memory = get_memory(db, user, memory_id)
    memory.content = snapshot["content"]
    db.flush()
    return memory
