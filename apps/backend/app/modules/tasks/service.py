import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.database.query import contains
from app.modules.tasks.errors import TaskNotFoundError
from app.modules.tasks.models import Task, TaskPriority, TaskStatus
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

UPDATABLE_FIELDS = frozenset({"title", "description", "status", "priority", "due_date"})

_DONE = TaskStatus.DONE.value
_PRIORITY_RANK = case(
    (Task.priority == TaskPriority.HIGH.value, 0),
    (Task.priority == TaskPriority.MEDIUM.value, 1),
    else_=2,
)


def list_tasks(
    db: Session,
    user: User,
    *,
    status: TaskStatus | None = None,
    open_only: bool = False,
    due_from: date | None = None,
    due_to: date | None = None,
    or_in_progress: bool = False,
    search: str | None = None,
    limit: int,
    offset: int,
) -> tuple[list[Task], int]:
    """One page of the user's tasks and the total.

    Open tasks come first, ordered by due date (undated last), then priority, then
    newest. Completed tasks follow, most recently completed first. `due_from`/`due_to`
    are inclusive and exclude undated tasks. `or_in_progress` adds to them the tasks that are
    in progress, whatever their date.
    """
    stmt = scope_to_owner(select(Task), Task.user_id, user)
    if status is not None:
        stmt = stmt.where(Task.status == status.value)
    if open_only:
        stmt = stmt.where(Task.status != _DONE)
    due = []
    if due_from is not None:
        due.append(Task.due_date >= due_from)
    if due_to is not None:
        due.append(Task.due_date <= due_to)
    if due:
        started = Task.status == TaskStatus.IN_PROGRESS.value
        stmt = stmt.where(or_(and_(*due), started) if or_in_progress else and_(*due))
    if search:
        stmt = stmt.where(contains(Task.title, search))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = (
        stmt.order_by(
            case((Task.status == _DONE, 1), else_=0),
            Task.completed_at.desc().nulls_last(),
            Task.due_date.asc().nulls_last(),
            _PRIORITY_RANK,
            Task.created_at.desc(),
            Task.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(page)), total


def get_task(db: Session, user: User, task_id: uuid.UUID) -> Task:
    stmt = scope_to_owner(select(Task), Task.user_id, user).where(Task.id == task_id)
    task: Task | None = db.scalar(stmt)
    if task is None:
        raise TaskNotFoundError()
    return task


def _set_status(task: Task, status: TaskStatus) -> None:
    was_done = task.status == _DONE
    task.status = status.value
    if status is TaskStatus.DONE and not was_done:
        task.completed_at = utcnow()
    elif status is not TaskStatus.DONE:
        task.completed_at = None


def create_task(
    db: Session,
    user: User,
    *,
    title: str,
    description: str | None = None,
    status: TaskStatus = TaskStatus.TODO,
    priority: TaskPriority = TaskPriority.MEDIUM,
    due_date: date | None = None,
) -> Task:
    task = Task(
        user_id=user.id,
        title=title,
        description=description,
        priority=priority.value,
        due_date=due_date,
        status=TaskStatus.TODO.value,
    )
    _set_status(task, status)
    db.add(task)
    db.flush()
    return task


def update_task(db: Session, user: User, task_id: uuid.UUID, changes: dict[str, Any]) -> Task:
    """Apply a partial update. `changes` holds only the fields the client sent."""
    unknown = changes.keys() - UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"Not updatable: {sorted(unknown)}")
    task = get_task(db, user, task_id)
    for field, value in changes.items():
        if field == "status":
            _set_status(task, TaskStatus(value))
        elif field == "priority":
            task.priority = TaskPriority(value).value
        else:
            setattr(task, field, value)
    db.flush()
    return task


def delete_task(db: Session, user: User, task_id: uuid.UUID) -> None:
    db.delete(get_task(db, user, task_id))
    db.flush()


def _stamp(value: datetime | None) -> str | None:
    # SQLite hands back naive values that are stored as UTC; snapshots are always aware.
    if value is None:
        return None
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).isoformat()


def snapshot_task(task: Task) -> dict[str, Any]:
    """Every column that matters for restoring the task, JSON-safe."""
    return {
        "id": str(task.id),
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "completed_at": _stamp(task.completed_at),
        "created_at": _stamp(task.created_at),
        "updated_at": _stamp(task.updated_at),
    }


def _snapshot_columns(snapshot: dict[str, Any]) -> dict[str, Any]:
    # Written verbatim, not through `_set_status`: completed_at must stay what it was.
    return {
        "title": snapshot["title"],
        "description": snapshot["description"],
        "status": snapshot["status"],
        "priority": snapshot["priority"],
        "due_date": date.fromisoformat(snapshot["due_date"]) if snapshot["due_date"] else None,
        "completed_at": (
            datetime.fromisoformat(snapshot["completed_at"]) if snapshot["completed_at"] else None
        ),
    }


def restore_task(db: Session, user: User, snapshot: dict[str, Any]) -> Task:
    """Re-insert a deleted task with its original id and timestamps."""
    task = Task(
        id=uuid.UUID(snapshot["id"]),
        user_id=user.id,
        created_at=datetime.fromisoformat(snapshot["created_at"]),
        updated_at=datetime.fromisoformat(snapshot["updated_at"]),
        **_snapshot_columns(snapshot),
    )
    db.add(task)
    db.flush()
    return task


def revert_task(db: Session, user: User, task_id: uuid.UUID, snapshot: dict[str, Any]) -> Task:
    """Put an existing task back to a snapshot; `updated_at` is refreshed, not restored."""
    task = get_task(db, user, task_id)
    for field, value in _snapshot_columns(snapshot).items():
        setattr(task, field, value)
    db.flush()
    return task
