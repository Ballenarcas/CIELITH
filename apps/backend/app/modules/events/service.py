from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.events.models import Event, Job
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner


def enqueue(
    db: Session,
    user: User,
    *,
    kind: str,
    payload: dict[str, Any] | None = None,
    run_at: datetime | None = None,
    event: Event | None = None,
    urgent: bool = False,
) -> Job:
    """Add a job, due now unless `run_at` says otherwise. It exists once the caller commits.

    Unless `urgent`, it also waits for the end of the user's quiet hours.
    """
    job = Job(
        user_id=user.id,
        event_id=event.id if event else None,
        kind=kind,
        payload=payload or {},
        run_at=run_at or utcnow(),
        urgent=urgent,
    )
    db.add(job)
    db.flush()
    return job


def record_event(
    db: Session,
    user: User,
    *,
    source: str,
    external_id: str,
    kind: str,
    payload: dict[str, Any],
    urgent: bool = False,
) -> tuple[Event, bool]:
    """Store an event and the job that handles it, together.

    `urgent` is for our code to decide, never for the untrusted payload.

    Returns the event and whether it is new. A repeated one changes nothing: the first
    version stays and no second job is created.
    """
    event = Event(
        user_id=user.id, source=source, external_id=external_id, kind=kind, payload=payload
    )
    try:
        # The unique constraint decides, so simultaneous deliveries cannot both win. The
        # savepoint keeps the caller's transaction usable for the one that loses.
        with db.begin_nested():
            db.add(event)
    except IntegrityError:
        stored: Event | None = db.scalar(
            scope_to_owner(select(Event), Event.user_id, user).where(
                Event.source == source, Event.external_id == external_id
            )
        )
        if stored is None:  # refused for another reason than being a repeat
            raise
        return stored, False
    enqueue(db, user, kind=kind, event=event, urgent=urgent)
    return event, True
