"""Quiet hours: the clock arithmetic, the settings API and the jobs that wait."""

from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.events import queue
from app.modules.events.models import Job
from app.modules.events.service import enqueue, record_event
from app.modules.users.models import User, UserSettings
from app.modules.users.quiet_hours import quiet_until
from tests.test_worker import run_next, utc

NIGHT = (time(22), time(8))
SETTINGS = "/api/v1/settings"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "end"),
    [
        # Winter, UTC+1: from 21:00 to 07:00 UTC.
        ("2026-12-20 20:59", None),
        ("2026-12-20 21:00", "2026-12-21 07:00"),
        ("2026-12-20 23:30", "2026-12-21 07:00"),
        ("2026-12-21 06:59", "2026-12-21 07:00"),
        ("2026-12-21 07:00", None),
        # The night of 28 March is an hour shorter and the one of 31 October an hour longer.
        ("2027-03-27 21:00", "2027-03-28 06:00"),
        ("2027-10-30 20:00", "2027-10-31 07:00"),
    ],
)
def test_a_night_in_madrid(now: str, end: str | None) -> None:
    assert quiet_until(at(now), "Europe/Madrid", *NIGHT) == (at(end) if end else None)


def test_quiet_hours_within_one_day() -> None:
    siesta = (time(14), time(16))
    assert quiet_until(at("2026-12-20 14:00"), "Europe/Madrid", *siesta) == at("2026-12-20 15:00")
    assert quiet_until(at("2026-12-20 12:59"), "Europe/Madrid", *siesta) is None
    assert quiet_until(at("2026-12-20 15:00"), "Europe/Madrid", *siesta) is None


@pytest.mark.parametrize(
    ("zone", "day"),
    [
        ("Europe/Madrid", "2027-03-28"),
        ("Europe/Madrid", "2027-10-31"),
        ("America/Havana", "2027-03-14"),  # changes at midnight
        ("America/Havana", "2027-11-07"),
        ("Australia/Lord_Howe", "2027-04-04"),  # changes by half an hour
        ("Australia/Lord_Howe", "2027-10-03"),
    ],
)
def test_the_end_is_always_ahead_when_the_clocks_change(zone: str, day: str) -> None:
    # An end in the past would make the worker move the same job for ever.
    first = at(f"{day} 00:00") - timedelta(days=1)
    for start, end in (NIGHT, (time(22), time(2, 30)), (time(23), time(0, 15)), (time(1), time(2))):
        for minutes in range(0, 3 * 24 * 60, 5):
            now = first + timedelta(minutes=minutes)
            until = quiet_until(now, zone, start, end)
            assert until is None or now < until <= now + timedelta(hours=25)


def set_quiet_hours(db: Session, user: User, now: datetime, *, quiet: bool) -> datetime:
    """Quiet hours in UTC around `now`, or just after it. Returns their end."""
    start = now - timedelta(hours=1) if quiet else now + timedelta(hours=1)
    end = now.replace(second=0, microsecond=0) + timedelta(hours=2)
    settings = db.get_one(UserSettings, user.id)
    settings.timezone = "UTC"
    settings.quiet_start, settings.quiet_end = start.time(), end.time()
    return end


def test_a_job_waits_for_the_end_of_the_quiet_hours_and_an_urgent_one_does_not(
    db: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = at("2027-01-10 23:10")
    monkeypatch.setattr(queue, "utcnow", lambda: now)
    end = set_quiet_hours(db, user, now, quiet=True)
    past = now - timedelta(minutes=1)
    waiting = enqueue(db, user, kind="k", payload={"title": "Waits"}, run_at=past)
    urgent = enqueue(db, user, kind="k", payload={"title": "Now"}, run_at=past, urgent=True)

    assert run_next(db) is True and run_next(db) is False
    assert (urgent.status, waiting.status, waiting.attempts) == ("done", "pending", 0)
    assert utc(waiting.run_at) == end == at("2027-01-11 01:10")

    monkeypatch.setattr(queue, "utcnow", lambda: end)
    assert run_next(db) is True
    assert (waiting.status, waiting.attempts) == ("done", 1)


def test_outside_the_quiet_hours_nothing_waits(db: Session, user: User) -> None:
    set_quiet_hours(db, user, datetime.now(UTC), quiet=False)
    job = enqueue(db, user, kind="k", payload={"title": "Now"})
    assert run_next(db) is True and job.status == "done"


def test_an_interrupted_job_also_waits(db: Session, user: User) -> None:
    now = datetime.now(UTC)
    end = set_quiet_hours(db, user, now, quiet=True)
    job = enqueue(db, user, kind="k", payload={"title": "Interrupted"})
    job.status, job.attempts, job.lease_until = "running", 1, now - timedelta(seconds=1)
    assert run_next(db) is False
    assert (job.status, job.attempts) == ("pending", 1) and job.lease_until is None
    assert utc(job.run_at) == end


def test_the_job_of_an_urgent_event_is_urgent(db: Session, user: User) -> None:
    for external_id, urgent in (("a", True), ("b", False)):
        record_event(
            db,
            user,
            source="s",
            external_id=external_id,
            kind=external_id,
            payload={},
            urgent=urgent,
        )
    jobs = {job.kind: job.urgent for job in db.scalars(select(Job))}
    assert jobs == {"a": True, "b": False}


def test_settings_are_changed_and_read_back(client: TestClient, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}

    def change(body: dict[str, Any]) -> dict[str, Any]:
        response = client.patch(SETTINGS, json=body, headers=headers)
        assert response.status_code == 200, response.text
        assert client.get("/api/v1/auth/me").json()["settings"] == response.json()
        result: dict[str, Any] = response.json()
        return result

    quiet = {"quiet_start": "22:00", "quiet_end": "07:30"}
    saved = change({"timezone": "America/Bogota", **quiet})
    others = {"locale": "es-ES", "briefing_at": None, "event_notice_minutes": 15}
    assert saved == {"timezone": "America/Bogota", **others, **quiet}
    assert change({"timezone": "UTC"}) == {**saved, "timezone": "UTC"}  # the rest is kept
    assert change({"quiet_start": None, "quiet_end": None})["quiet_start"] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"timezone": "Mars/Olympus"},
        {"timezone": "../etc/passwd"},
        {"timezone": ""},
        {"timezone": None},
        {"quiet_start": "22:00"},
        {"quiet_start": None},
        {"quiet_start": "22:00", "quiet_end": None},
        {"quiet_start": "22:00", "quiet_end": "22:00"},
        {"quiet_start": "22:00:30", "quiet_end": "07:00"},
        {"quiet_start": "22:00Z", "quiet_end": "07:00"},
        {"quiet_start": "25:00", "quiet_end": "07:00"},
        {"locale": "en-GB"},
    ],
)
def test_invalid_settings_are_refused(client: TestClient, csrf: str, bad: dict[str, Any]) -> None:
    response = client.patch(SETTINGS, json=bad, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 422


def test_settings_need_a_session_and_its_csrf_token(client: TestClient, user: User) -> None:
    assert client.patch(SETTINGS, json={"timezone": "UTC"}).status_code == 401


def test_the_database_refuses_half_quiet_hours(db: Session, user: User) -> None:
    db.get_one(UserSettings, user.id).quiet_start = time(22)
    with pytest.raises(IntegrityError):
        db.flush()
