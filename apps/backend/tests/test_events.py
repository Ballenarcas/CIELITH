"""Events and jobs: an event is stored once, together with the job that handles it."""

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.events.models import Event, Job
from app.modules.events.service import enqueue, record_event
from app.modules.users.models import User

REPORT: dict[str, Any] = {
    "source": "simulator",
    "external_id": "evt-1",
    "kind": "parcel.arrived",
    "payload": {"title": "Parcel"},
}


def count(db: Session, model: type[Event] | type[Job]) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_a_new_event_is_stored_with_its_pending_job(db: Session, user: User) -> None:
    event, created = record_event(db, user, **REPORT)
    db.commit()
    assert created is True and event.payload == {"title": "Parcel"}
    job = db.scalars(select(Job)).one()
    assert (job.event_id, job.user_id, job.kind) == (event.id, user.id, "parcel.arrived")
    assert (job.status, job.attempts, job.max_attempts) == ("pending", 0, 5)


def test_a_repeated_event_changes_nothing_and_keeps_the_transaction(
    db: Session, user: User
) -> None:
    first, _ = record_event(db, user, **REPORT)
    again, created = record_event(db, user, **{**REPORT, "payload": {"title": "Changed"}})
    assert created is False and again.id == first.id
    enqueue(db, user, kind="later")  # the caller's transaction is still usable
    db.commit()
    db.expire_all()
    assert count(db, Event) == 1 and first.payload == {"title": "Parcel"}
    assert sorted(db.scalars(select(Job.kind))) == ["later", "parcel.arrived"]


def test_the_same_id_is_another_event_for_another_source_or_user(
    db: Session, user: User, other_user: User
) -> None:
    record_event(db, user, **REPORT)
    assert record_event(db, user, **{**REPORT, "source": "calendar"})[1] is True
    event, created = record_event(db, other_user, **REPORT)
    assert created is True and event.user_id == other_user.id


def test_an_invalid_event_is_an_error_not_a_repeat(db: Session, user: User) -> None:
    with pytest.raises(IntegrityError):
        record_event(db, user, **{**REPORT, "external_id": " "})


def test_event_and_job_disappear_together_if_the_caller_rolls_back(db: Session, user: User) -> None:
    record_event(db, user, **REPORT)
    db.rollback()
    assert count(db, Event) == count(db, Job) == 0


def test_a_job_can_wait_for_a_later_time(db: Session, user: User) -> None:
    when = datetime(2027, 3, 28, 7, 0, tzinfo=UTC)
    job = enqueue(db, user, kind="reminder", payload={"text": "Call"}, run_at=when)
    assert job.run_at == when and job.event_id is None


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "paused"},
        {"status": "running"},  # running without a lease
        {"lease_until": datetime(2027, 1, 1, tzinfo=UTC)},  # a lease nobody holds
        {"max_attempts": 0},
    ],
)
def test_the_database_refuses_impossible_jobs(db: Session, user: User, bad: dict[str, Any]) -> None:
    db.add(Job(user_id=user.id, kind="x", payload={}, **bad))
    with pytest.raises(IntegrityError):
        db.flush()
