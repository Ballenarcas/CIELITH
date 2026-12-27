import uuid
from datetime import UTC, datetime, tzinfo
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import user_zone, utcnow
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.notifications.service import notify
from app.modules.push import service as push
from app.modules.reminders.errors import ReminderInPastError, ReminderNotFoundError
from app.modules.reminders.models import Reminder
from app.modules.users.models import User
from app.modules.users.service import get_settings_for, scope_to_owner

JOB_KIND = "reminder"


def list_pending(db: Session, user: User, *, limit: int) -> tuple[list[Reminder], int]:
    """The user's reminders that have not been delivered, soonest first, and their total."""
    stmt = scope_to_owner(select(Reminder), Reminder.user_id, user).where(
        Reminder.notified_at.is_(None)
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    return list(db.scalars(stmt.order_by(Reminder.remind_at, Reminder.id).limit(limit))), total


def get_reminder(db: Session, user: User, reminder_id: uuid.UUID) -> Reminder:
    """Locks the row: it must not be delivered while the caller decides to delete it."""
    reminder: Reminder | None = db.scalar(
        scope_to_owner(select(Reminder), Reminder.user_id, user)
        .where(Reminder.id == reminder_id)
        .with_for_update()
    )
    if reminder is None:
        raise ReminderNotFoundError()
    return reminder


def due_at(local: datetime, zone: tzinfo, now: datetime) -> datetime | None:
    """The instant of a local time, or None if it has passed.

    An hour that is repeated when the clocks go back is its second time once the first passed.
    """
    for fold in (0, 1):
        try:
            due = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        except OverflowError:  # the first or the last hours that a date can hold
            return None
        if due > now:
            return due
    return None


def _schedule(db: Session, user: User, reminder: Reminder) -> Reminder:
    db.add(reminder)
    db.flush()
    enqueue(
        db,
        user,
        kind=JOB_KIND,
        payload={"reminder_id": str(reminder.id)},
        run_at=reminder.remind_at,
        urgent=True,  # the user chose this time, so quiet hours do not move it
    )
    return reminder


def create_reminder(db: Session, user: User, *, text: str, remind_at: datetime) -> Reminder:
    return _schedule(db, user, Reminder(user_id=user.id, text=text, remind_at=remind_at))


def create_at(db: Session, user: User, *, text: str, local: datetime) -> Reminder:
    """At a local time in the user's time zone."""
    zone, _ = user_zone(get_settings_for(db, user.id).timezone)
    due = due_at(local, zone, utcnow())
    if due is None:
        raise ReminderInPastError()
    return create_reminder(db, user, text=text, remind_at=due)


def delete_reminder(db: Session, user: User, reminder_id: uuid.UUID) -> None:
    """Its job stays and will find nothing to deliver."""
    db.delete(get_reminder(db, user, reminder_id))
    db.flush()


def deliver(db: Session, job: Job) -> None:
    """Job handler: turn a due reminder into a notice, once."""
    reminder = db.scalar(
        select(Reminder)
        .where(
            Reminder.id == uuid.UUID(job.payload["reminder_id"]), Reminder.user_id == job.user_id
        )
        .with_for_update()
    )
    # Deleted, or already delivered by another job: one that was deleted and restored has two.
    if reminder is None or reminder.notified_at is not None:
        return
    reminder.notified_at = utcnow()
    notify(db, reminder.user_id, kind=JOB_KIND, text=reminder.text, link="/")
    push.announce(db, reminder.user_id, "reminder")


def local_time(db: Session, user: User, reminder: Reminder) -> datetime:
    """When it is due, in the user's time zone."""
    zone, _ = user_zone(get_settings_for(db, user.id).timezone)
    return _aware(reminder.remind_at).astimezone(zone)


def _aware(value: datetime) -> datetime:
    # SQLite hands back naive values that are stored as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def snapshot_reminder(db: Session, user: User, reminder: Reminder) -> dict[str, Any]:
    """Every column that matters for restoring the reminder, JSON-safe."""
    return {
        "id": str(reminder.id),
        "text": reminder.text,
        # In the user's zone, because the action card shows it.
        "remind_at": local_time(db, user, reminder).isoformat(),
        "created_at": _aware(reminder.created_at).isoformat(),
        "updated_at": _aware(reminder.updated_at).isoformat(),
    }


def restore_reminder(db: Session, user: User, snapshot: dict[str, Any]) -> Reminder:
    """Re-insert a deleted reminder and schedule it again; if its time passed, it is due now."""
    return _schedule(
        db,
        user,
        Reminder(
            id=uuid.UUID(snapshot["id"]),
            user_id=user.id,
            text=snapshot["text"],
            # UTC: SQLite would drop the offset.
            remind_at=datetime.fromisoformat(snapshot["remind_at"]).astimezone(UTC),
            created_at=datetime.fromisoformat(snapshot["created_at"]),
            updated_at=datetime.fromisoformat(snapshot["updated_at"]),
        ),
    )
