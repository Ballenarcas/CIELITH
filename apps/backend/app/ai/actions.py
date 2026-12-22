"""The assistant's action log and undo.

Every write the assistant makes is recorded with a before and an after snapshot. Column
knowledge stays in the module services (`snapshot_*`, `restore_*`, `revert_*`); this file only
decides what may be undone and when. Snapshots are never logged and never returned by the API.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.errors import ActionAlreadyUndoneError, ActionConflictError, ActionNotFoundError
from app.ai.models import AssistantAction
from app.ai.schemas import ActionOut
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.conversations import service as conversations
from app.modules.memories import service as memories
from app.modules.memories.errors import MemoryNotFoundError
from app.modules.memories.models import Memory
from app.modules.reminders import service as reminders
from app.modules.reminders.errors import ReminderNotFoundError
from app.modules.reminders.models import Reminder
from app.modules.tasks import service as tasks
from app.modules.tasks.errors import TaskNotFoundError
from app.modules.tasks.models import Task
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

_NOT_FOUND = (TaskNotFoundError, MemoryNotFoundError, ReminderNotFoundError)
_LABEL_CHARS = 80
# Fields that follow from others (or from the clock): not worth listing as "changed".
_DERIVED = frozenset({"updated_at", "completed_at"})

_MODEL: dict[str, Any] = {"task": Task, "memory": Memory, "reminder": Reminder}
_GET: dict[str, Callable[..., Any]] = {
    "task": tasks.get_task,
    "memory": memories.get_memory,
    "reminder": reminders.get_reminder,
}
_DELETE: dict[str, Callable[..., None]] = {
    "task": tasks.delete_task,
    "memory": memories.delete_memory,
    "reminder": reminders.delete_reminder,
}
_RESTORE: dict[str, Callable[..., Any]] = {
    "task": tasks.restore_task,
    "reminder": reminders.restore_reminder,
}
_REVERT: dict[str, Callable[..., Any]] = {
    "task": tasks.revert_task,
    "memory": memories.revert_memory,
}


# --- recording and reading -----------------------------------------------------------


def record(
    db: Session,
    user: User,
    conversation_id: uuid.UUID,
    *,
    entity: str,
    entity_id: uuid.UUID,
    operation: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> AssistantAction:
    action = AssistantAction(
        user_id=user.id,
        conversation_id=conversation_id,
        entity=entity,
        entity_id=entity_id,
        operation=operation,
        before=before,
        after=after,
        # Several writes fit in one clock tick, and the list is ordered by this value.
        created_at=conversations.next_timestamp(db, conversation_id, AssistantAction),
    )
    db.add(action)
    db.flush()
    return action


def label(entity: str, shown: dict[str, Any]) -> str:
    if entity == "task":  # titles are short: shown whole
        return str(shown.get("title") or "")
    if entity == "reminder":  # with its local time, so a wrong one is seen at once
        return f"{shown['text']}, {datetime.fromisoformat(shown['remind_at']):%Y-%m-%d %H:%M}"
    return cut(str(shown.get("content") or ""))  # a memory has no title: its text


def cut(text: str) -> str:
    """Short enough for a list."""
    return text if len(text) <= _LABEL_CHARS else text[:_LABEL_CHARS].rstrip() + "…"


def to_out(action: AssistantAction) -> ActionOut:
    shown = (action.before if action.operation == "delete" else action.after) or {}
    before, after = action.before or {}, action.after or {}
    fields = (
        [k for k in after if k not in _DERIVED and before.get(k) != after[k]]
        if action.operation == "update"
        else []
    )
    return ActionOut.model_validate(
        {
            "id": action.id,
            "conversation_id": action.conversation_id,
            "message_id": action.message_id,
            "entity": action.entity,
            "entity_id": action.entity_id,
            "operation": action.operation,
            "label": label(action.entity, shown),
            "fields": fields,
            "created_at": action.created_at,
            "undone_at": action.undone_at,
        }
    )


def list_actions(
    db: Session, user: User, conversation_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[AssistantAction], int]:
    """One page of a conversation's actions, oldest first, and the total."""
    conversations.get_conversation(db, user, conversation_id)  # ownership: 404 otherwise
    stmt = scope_to_owner(select(AssistantAction), AssistantAction.user_id, user).where(
        AssistantAction.conversation_id == conversation_id
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = stmt.order_by(AssistantAction.created_at, AssistantAction.id).limit(limit).offset(offset)
    return list(db.scalars(page)), total


# --- undo ----------------------------------------------------------------------------


def _utc(value: datetime) -> datetime:
    # SQLite returns naive values for timezone-aware columns; they are stored as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _untouched(item: Any, after: dict[str, Any] | None) -> bool:
    """The item still has the `updated_at` the assistant's write left on it."""
    if after is None:
        return False
    return _utc(item.updated_at) == _utc(datetime.fromisoformat(after["updated_at"]))


def _snapshot(value: dict[str, Any] | None) -> dict[str, Any]:
    if value is None:
        raise ActionConflictError()  # a row without its snapshot cannot be undone safely
    return value


def _undo_create(db: Session, user: User, action: AssistantAction) -> None:
    try:
        item = _GET[action.entity](db, user, action.entity_id)
    except _NOT_FOUND:
        return  # already gone: nothing to delete
    if not _untouched(item, action.after):
        raise ActionConflictError()
    _DELETE[action.entity](db, user, action.entity_id)


def _undo_update(db: Session, user: User, action: AssistantAction) -> None:
    before = _snapshot(action.before)
    try:
        item = _GET[action.entity](db, user, action.entity_id)
    except _NOT_FOUND:
        raise ActionConflictError() from None
    if not _untouched(item, action.after):
        raise ActionConflictError()
    _REVERT[action.entity](db, user, action.entity_id, before)


def _undo_delete(db: Session, user: User, action: AssistantAction) -> None:
    before = _snapshot(action.before)
    if db.get(_MODEL[action.entity], action.entity_id) is not None:
        raise ActionConflictError()
    _RESTORE[action.entity](db, user, before)


_UNDO = {"create": _undo_create, "update": _undo_update, "delete": _undo_delete}


def undo_action(db: Session, user: User, action_id: uuid.UUID) -> AssistantAction:
    """Undo one action, or refuse rather than overwrite newer work. Flushes; the caller commits."""
    audit.lock(db)
    action: AssistantAction | None = db.scalar(
        scope_to_owner(select(AssistantAction), AssistantAction.user_id, user)
        .where(AssistantAction.id == action_id)
        .with_for_update()
    )
    if action is None:
        raise ActionNotFoundError()
    if action.undone_at is not None:
        raise ActionAlreadyUndoneError()
    _UNDO[action.operation](db, user, action)
    action.undone_at = utcnow()
    db.flush()
    audit.record(
        db,
        user.id,
        actor="owner",
        action="undo",
        outcome="executed",
        entity=action.entity,
        entity_id=action.entity_id,
        args={"action_id": str(action.id)},
    )
    return action
