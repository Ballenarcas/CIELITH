"""The daily briefing: a notice, at the time the owner chose, with what waits today.

Code writes it, so it costs nothing. The only words that are not ours are the titles of the
owner's tasks in progress: nothing a stranger wrote gets there.
"""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.core.time import as_utc, user_zone, utcnow
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.mail.models import Email, Reply
from app.modules.notifications.service import notify
from app.modules.push import service as push
from app.modules.reminders.models import Reminder
from app.modules.tasks.models import TaskStatus
from app.modules.tasks.service import list_tasks
from app.modules.users.models import User, UserSettings
from app.modules.users.service import get_settings_for, scope_to_owner

JOB_KIND = "briefing"
# A reply the owner sent from another program is not known here, so older email would stay
# in every briefing for ever.
EMAIL_WITHIN = timedelta(days=1)
# What fits in a notice.
TITLES = 3
TITLE_CHARS = 60


def next_time(now: datetime, timezone: str, at: time) -> datetime:
    """The first `at` after `now` in the user's time zone."""
    zone, _ = user_zone(timezone)
    day = now.astimezone(zone).date()
    while (due := datetime.combine(day, at, zone).astimezone(UTC)) <= now:
        day += timedelta(days=1)
    return due


def schedule(db: Session, user: User) -> None:
    """Plan the next one after the owner changed the time or the time zone."""
    settings = get_settings_for(db, user.id)
    if settings.briefing_at is None:
        settings.briefing_next = None
        db.flush()
        return
    due = next_time(utcnow(), settings.timezone, settings.briefing_at)
    if settings.briefing_next is not None and as_utc(settings.briefing_next) == due:
        return
    settings.briefing_next = due
    enqueue(db, user, kind=JOB_KIND, payload={"due": due.isoformat()}, run_at=due)


def deliver(db: Session, job: Job) -> None:
    """Job handler. Only the job of `briefing_next` counts: any other is from an old setting."""
    settings = db.scalar(
        select(UserSettings).where(UserSettings.user_id == job.user_id).with_for_update()
    )
    if settings is None or settings.briefing_next is None:
        return
    if as_utc(settings.briefing_next).isoformat() != job.payload["due"]:
        return
    user = db.get_one(User, job.user_id)
    notify(db, user.id, kind=JOB_KIND, text=summary(db, user), link="/")
    push.announce(db, user.id, "briefing")
    schedule(db, user)


def _today(db: Session, user: User) -> tuple[date, datetime]:
    """The day in the user's time zone, and when it ends."""
    zone, _ = user_zone(get_settings_for(db, user.id).timezone)
    day = utcnow().astimezone(zone).date()
    return day, datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC)


def reminders_today(db: Session, user: User) -> list[Reminder]:
    _, end = _today(db, user)
    stmt = scope_to_owner(select(Reminder), Reminder.user_id, user)
    pending = stmt.where(Reminder.notified_at.is_(None), Reminder.remind_at < end)
    return list(db.scalars(pending.order_by(Reminder.remind_at, Reminder.id)))


def emails_to_answer(db: Session, user: User) -> int:
    """Of the last day, those that need a reply and have none from here."""
    answered = exists().where(
        Reply.email_id == Email.id, Reply.status.in_(("approved", "sending", "sent"))
    )
    stmt = scope_to_owner(select(func.count()).select_from(Email), Email.user_id, user)
    since = utcnow() - EMAIL_WITHIN
    return (
        db.scalar(stmt.where(Email.category == "reply", Email.received_at >= since, ~answered)) or 0
    )


def _count(number: int, one: str, many: str) -> str | None:
    return f"{number} {one if number == 1 else many}" if number else None


def summary(db: Session, user: User) -> str:
    day, _ = _today(db, user)
    before = day - timedelta(days=1)
    _, due = list_tasks(db, user, open_only=True, due_from=day, due_to=day, limit=1, offset=0)
    _, late = list_tasks(db, user, open_only=True, due_to=before, limit=1, offset=0)
    parts = [
        _count(due, "task for today", "tasks for today"),
        _count(late, "overdue task", "overdue tasks"),
        _count(len(reminders_today(db, user)), "reminder", "reminders"),
        _count(emails_to_answer(db, user), "new email to answer", "new emails to answer"),
    ]
    found = [part for part in parts if part]
    text = f"Your day: {', '.join(found) or 'nothing is due'}."
    started, total = list_tasks(db, user, status=TaskStatus.IN_PROGRESS, limit=TITLES, offset=0)
    if started:
        titles = [f"“{task.title[:TITLE_CHARS]}”" for task in started]
        more = f" and {total - len(started)} more" if total > len(started) else ""
        text += f" In progress: {', '.join(titles)}{more}."
    return text
