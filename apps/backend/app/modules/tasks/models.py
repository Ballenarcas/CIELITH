import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base

TITLE_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 4000


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class TaskPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def _values(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(TaskStatus)})", name="status"),
        CheckConstraint(f"priority IN ({_values(TaskPriority)})", name="priority"),
        CheckConstraint("length(trim(title)) > 0", name="title_not_blank"),
        # A task is done exactly when it has a completion time.
        CheckConstraint("(status = 'done') = (completed_at IS NOT NULL)", name="completed_at"),
        # Owner filter plus the common "open tasks by due date" views.
        Index("ix_tasks_user_id_status_due_date", "user_id", "status", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    description: Mapped[str | None] = mapped_column(String(DESCRIPTION_MAX_LENGTH), default=None)
    status: Mapped[str] = mapped_column(
        String(16), default=TaskStatus.TODO.value, server_default=TaskStatus.TODO.value
    )
    priority: Mapped[str] = mapped_column(
        String(8), default=TaskPriority.MEDIUM.value, server_default=TaskPriority.MEDIUM.value
    )
    # A calendar day, not an instant: "due on the 14th" means the user's 14th.
    due_date: Mapped[date | None] = mapped_column(Date, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
