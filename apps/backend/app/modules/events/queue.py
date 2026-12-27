"""The durable queue of ADR 0004: claim a job under a lease, then complete it or fail it.

`attempts` grows with every claim, so it also identifies the claim: a worker that lost its
lease can no longer change the job. Times come from the clock of the application.
"""

import random
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.events.models import MAX_ATTEMPTS, Job, JobStatus
from app.modules.notifications.service import notify
from app.modules.push import service as push
from app.modules.users.models import UserSettings
from app.modules.users.quiet_hours import quiet_until

LEASE = timedelta(seconds=60)
RETRY_BASE = timedelta(seconds=30)
RETRY_MAX = timedelta(hours=1)
NEEDS_ATTENTION = (JobStatus.DEAD.value, JobStatus.REVIEW.value)


def _quiet_until(db: Session, job: Job, now: datetime) -> datetime | None:
    settings = db.get(UserSettings, job.user_id)
    if job.urgent or settings is None:
        return None
    start, end = settings.quiet_start, settings.quiet_end
    if start is None or end is None:
        return None
    return quiet_until(now, settings.timezone, start, end)


def _notify_given_up(db: Session, job: Job) -> None:
    text = f"The background task “{job.kind}” was stopped. Failed attempts: {job.attempts}."
    if job.kind == push.JOB_KIND:  # telling the devices would fail in the same way, for ever
        notify(db, job.user_id, kind="job_failed", text=text)
    else:
        push.report_problem(db, job.user_id, kind="job_failed", text=text)


def claim(db: Session) -> Job | None:
    """Take the oldest due job, or one whose worker stopped renewing its lease.

    A job that is not urgent and falls due during its user's quiet hours is moved to their end
    instead, without using up an attempt.

    SKIP LOCKED lets several workers claim at once without waiting for each other. The claim
    must be committed before the work starts.
    """
    now = utcnow()
    available = (
        select(Job)
        .where(
            or_(
                and_(Job.status == JobStatus.PENDING.value, Job.run_at <= now),
                and_(Job.status == JobStatus.RUNNING.value, Job.lease_until <= now),
            )
        )
        .order_by(Job.run_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    while (job := db.scalar(available)) is not None:
        if job.attempts >= job.max_attempts:
            # A job that kills its worker every time must not be claimed for ever.
            job.status = JobStatus.DEAD.value
            job.lease_until = None
            job.last_error = "The worker stopped during the last attempt."
            _notify_given_up(db, job)
        elif (later := _quiet_until(db, job, now)) is not None:
            job.status = JobStatus.PENDING.value
            job.lease_until = None
            job.run_at = later
        else:
            job.status = JobStatus.RUNNING.value
            job.lease_until = now + LEASE
            job.attempts += 1
            db.flush()
            return job
        db.flush()
    return None


def _update_claimed(db: Session, job: Job, **values: Any) -> bool:
    """Change the job only while this claim still holds it."""
    changed = db.scalar(
        update(Job)
        .where(
            Job.id == job.id,
            Job.status == JobStatus.RUNNING.value,
            Job.attempts == job.attempts,
        )
        .values(**values)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None


def renew(db: Session, job: Job) -> bool:
    return _update_claimed(db, job, lease_until=utcnow() + LEASE)


def complete(db: Session, job: Job) -> bool:
    """Mark the job done in the transaction that holds its result, so both commit or neither.

    False means another worker took it over: the caller must roll back.
    """
    return _update_claimed(db, job, status=JobStatus.DONE.value, lease_until=None)


def retry_delay(attempts: int) -> timedelta:
    """30 s, 1 min, 2 min... up to an hour, less a random part so failures spread out."""
    delay: timedelta = min(RETRY_BASE * 2 ** min(attempts - 1, 10), RETRY_MAX)
    return delay * random.uniform(0.5, 1)  # noqa: S311 - not a secret


def fail(db: Session, job: Job, error: str) -> bool:
    """Schedule another attempt, or give the job up after the last one and tell its user."""
    if job.attempts >= job.max_attempts:
        given_up = _update_claimed(
            db, job, status=JobStatus.DEAD.value, lease_until=None, last_error=error
        )
        if given_up:
            _notify_given_up(db, job)
        return given_up
    return _update_claimed(
        db,
        job,
        status=JobStatus.PENDING.value,
        lease_until=None,
        run_at=utcnow() + retry_delay(job.attempts),
        last_error=error,
    )


def list_needing_attention(db: Session) -> Sequence[Job]:
    """Every account's jobs that nobody will run again. For the operator, not for the API."""
    return db.scalars(
        select(Job).where(Job.status.in_(NEEDS_ATTENTION)).order_by(Job.updated_at)
    ).all()


def retry(db: Session, job_id: uuid.UUID) -> bool:
    """Give a job from that list a new round of attempts. False if it is not in the list."""
    changed = db.scalar(
        update(Job)
        .where(Job.id == job_id, Job.status.in_(NEEDS_ATTENTION))
        # `attempts` is never reset: it identifies the claim.
        .values(
            status=JobStatus.PENDING.value,
            run_at=utcnow(),
            max_attempts=Job.attempts + MAX_ATTEMPTS,
        )
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None
