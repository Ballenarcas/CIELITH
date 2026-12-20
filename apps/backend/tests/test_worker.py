"""The queue and its worker. Concurrency and killed processes are tested on PostgreSQL."""

import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app import worker
from app.core.time import utcnow
from app.modules.events import queue
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.tasks.models import Task
from app.modules.tasks.service import create_task
from app.modules.users.models import User


def write_task(db: Session, job: Job) -> None:
    create_task(db, db.get_one(User, job.user_id), title=job.payload["title"])


def write_task_then_fail(db: Session, job: Job) -> None:
    write_task(db, job)
    raise ValueError(f"cannot handle {job.payload}")


def run_next(db: Session, handler: worker.Handler = write_task) -> bool:
    db.commit()
    opener = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    worked = worker.run_next(opener, {"k": handler})
    db.expire_all()
    return worked


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)  # SQLite returns times without a zone


def test_a_due_job_runs_once_and_a_future_one_waits(db: Session, user: User) -> None:
    due = enqueue(db, user, kind="k", payload={"title": "Now"})
    later = enqueue(
        db, user, kind="k", payload={"title": "Later"}, run_at=utcnow() + timedelta(hours=1)
    )
    assert run_next(db) is True
    assert run_next(db) is False
    assert db.scalars(select(Task.title)).all() == ["Now"]
    assert (due.status, due.attempts, due.lease_until) == ("done", 1, None)
    assert (later.status, later.attempts) == ("pending", 0)


def test_a_failure_undoes_the_work_hides_the_payload_and_is_retried_later(
    db: Session, user: User, caplog: pytest.LogCaptureFixture
) -> None:
    job = enqueue(db, user, kind="k", payload={"title": "Private"})
    with caplog.at_level(logging.ERROR):
        assert run_next(db, write_task_then_fail) is True
    assert db.scalars(select(Task)).all() == []
    assert (job.status, job.attempts, job.last_error) == ("pending", 1, "ValueError")
    assert timedelta(seconds=10) < utc(job.run_at) - utcnow() <= timedelta(seconds=30)
    assert "write_task_then_fail" in caplog.text and "Private" not in caplog.text
    assert run_next(db) is False  # not before its time


def test_the_last_failure_gives_the_job_up_until_someone_retries_it(
    db: Session, user: User
) -> None:
    job = enqueue(db, user, kind="k", payload={"title": "Third time"})
    job.max_attempts = 1
    run_next(db, write_task_then_fail)
    assert job.status == "dead" and run_next(db) is False
    assert queue.list_needing_attention(db) == [job]

    assert queue.retry(db, job.id) is True
    assert run_next(db) is True
    assert (job.status, job.attempts) == ("done", 2)
    assert queue.retry(db, job.id) is False and queue.retry(db, uuid.uuid4()) is False


def test_a_job_of_an_unknown_kind_is_kept_for_a_newer_worker(db: Session, user: User) -> None:
    job = enqueue(db, user, kind="from.the.future")
    assert run_next(db) is True
    assert (job.status, job.last_error) == ("pending", "UnknownJobKindError")


def abandon(job: Job, attempts: int) -> None:
    """Leave the job as a worker that died during that attempt would."""
    job.status, job.attempts = "running", attempts
    job.lease_until = utcnow() - timedelta(seconds=1)


def test_the_job_of_a_dead_worker_is_taken_over(db: Session, user: User) -> None:
    job = enqueue(db, user, kind="k", payload={"title": "Rescued"})
    abandon(job, attempts=1)
    assert run_next(db) is True
    assert (job.status, job.attempts) == ("done", 2)


def test_a_job_that_always_kills_its_worker_is_given_up(db: Session, user: User) -> None:
    job = enqueue(db, user, kind="k", payload={"title": "Poison"})
    abandon(job, attempts=job.max_attempts)
    assert run_next(db) is False
    assert job.status == "dead" and job.last_error is not None and "stopped" in job.last_error


def test_retries_wait_longer_each_time_up_to_an_hour() -> None:
    for attempts, seconds in ((1, 30), (2, 60), (5, 480), (50, 3600)):
        assert seconds / 2 <= queue.retry_delay(attempts).total_seconds() <= seconds


def test_the_worker_survives_a_database_outage_and_stops_when_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results: Iterator[Exception | bool] = iter(
        [OperationalError("SELECT 1", {}, Exception("down")), True, False]
    )
    waits: list[float] = []

    def next_result(*_: object) -> bool:
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(worker, "run_next", next_result)
    monkeypatch.setattr("app.worker.time.sleep", waits.append)
    worker.run(sessionmaker(), {}, lambda: len(waits) == 2)
    assert waits == [worker.ERROR_WAIT_SECONDS, worker.POLL_SECONDS]
