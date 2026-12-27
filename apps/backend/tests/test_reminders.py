"""Reminders, from the chat to the bell."""

import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import worker
from app.modules.auth.models import UserSession
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.notifications.models import Notification
from app.modules.notifications.service import notify
from app.modules.reminders import service as reminders
from app.modules.reminders.models import Reminder
from app.modules.users.models import User
from app.modules.users.service import get_settings_for
from tests.test_ai_actions import act, act_approved, undo
from tests.test_ai_tools import run

NOTIFICATIONS = "/api/v1/notifications"
# 22:30 in Madrid.
NOW = datetime(2026, 12, 20, 21, 30, tzinfo=UTC)


@pytest.fixture
def convo(db: Session, user: User) -> Conversation:
    conversation = conversations.create_conversation(db, user)
    db.commit()
    return conversation


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Set the time that the tools and the worker see."""

    def set_to(now: datetime) -> None:
        for module in (
            "ai.tools",
            "modules.events.queue",
            "modules.events.service",
            "modules.reminders.service",
        ):
            monkeypatch.setattr(f"app.{module}.utcnow", lambda: now)

    set_to(NOW)
    return set_to


def work(db: Session) -> int:
    """Run every due job with the worker's own handlers; returns how many ran."""
    db.commit()
    opener = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    ran = 0
    while worker.run_next(opener, worker.HANDLERS):
        ran += 1
    db.expire_all()
    return ran


def notices(db: Session) -> list[str]:
    return list(db.scalars(select(Notification.text).order_by(Notification.created_at)))


def test_a_reminder_is_set_in_local_time_and_delivered_once_when_due(
    db: Session, user: User, convo: Conversation, clock: Any
) -> None:
    made = act(db, user, convo, "create_reminder", {"text": " Call mum ", "at": "2026-12-21T18:00"})
    assert made["reminder"]["text"] == "Call mum" and made["reminder"]["at"] == "2026-12-21T18:00"
    assert run(db, user, "list_reminders")["reminders"] == [made["reminder"]]

    clock(datetime(2026, 12, 21, 16, 59, tzinfo=UTC))
    assert work(db) == 0 and notices(db) == []
    clock(datetime(2026, 12, 21, 17, 0, tzinfo=UTC))  # 18:00 in Madrid
    assert work(db) == 1 and notices(db) == ["Call mum"]
    assert run(db, user, "list_reminders")["total"] == 0

    again = db.scalars(select(Job)).one()
    enqueue(db, user, kind=again.kind, payload=again.payload)
    assert work(db) == 1 and notices(db) == ["Call mum"]


def test_a_reminder_keeps_its_time_during_quiet_hours(
    db: Session, user: User, convo: Conversation, clock: Any
) -> None:
    settings = get_settings_for(db, user.id)
    settings.quiet_start, settings.quiet_end = time(22), time(8)
    act(db, user, convo, "create_reminder", {"text": "Lock the door", "in_minutes": 30})
    clock(NOW + timedelta(minutes=30))
    assert work(db) == 1 and notices(db) == ["Lock the door"]


@pytest.mark.parametrize(
    ("when", "error"),
    [
        ({"at": "2026-12-20T22:30"}, "That time has passed: it is 2026-12-20T22:30 now."),
        ({}, "Send either at or in_minutes."),
        ({"at": "2026-12-21T18:00", "in_minutes": 5}, "Send either at or in_minutes."),
        ({"at": "2026-12-21"}, "Use YYYY-MM-DDTHH:MM."),
        ({"at": 1797861600}, "Use YYYY-MM-DDTHH:MM."),
        ({"at": "2026-12-21T18:00Z"}, "timezone"),
        ({"in_minutes": 0}, "greater than or equal to 1"),
    ],
)
def test_a_wrong_time_is_explained_and_nothing_is_written(
    db: Session, user: User, convo: Conversation, clock: Any, when: dict[str, Any], error: str
) -> None:
    out = act(db, user, convo, "create_reminder", {"text": "x", **when})
    assert error in out["error"]
    assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_undoing_a_new_reminder_silences_it(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, clock: Any
) -> None:
    made = act(db, user, convo, "create_reminder", {"text": "Never", "in_minutes": 5})
    actions = client.get("/api/v1/ai/actions", params={"conversation_id": str(convo.id)}).json()
    assert actions["items"][0]["label"] == "Never, 2026-12-20 22:35"
    assert undo(client, csrf, made["action_id"]).status_code == 200
    clock(NOW + timedelta(minutes=5))
    assert work(db) == 1 and notices(db) == []


def test_a_delivered_reminder_can_be_neither_undone_nor_deleted(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, clock: Any
) -> None:
    made = act(db, user, convo, "create_reminder", {"text": "Done", "in_minutes": 5})
    clock(NOW + timedelta(minutes=5))
    work(db)
    assert undo(client, csrf, made["action_id"]).json()["error"]["code"] == "action_conflict"
    out = act(db, user, convo, "delete_reminder", {"id": made["reminder"]["id"]})
    assert out == {"error": "That reminder was already delivered."}


@pytest.mark.parametrize("missed", [False, True])
def test_undoing_a_deletion_brings_the_reminder_back_even_if_its_time_passed(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    convo: Conversation,
    clock: Any,
    missed: bool,
) -> None:
    made = act(db, user, convo, "create_reminder", {"text": "Back", "in_minutes": 5})
    gone = act_approved(db, user, convo, "delete_reminder", {"id": made["reminder"]["id"]})
    assert gone["label"] == "Back, 2026-12-20 22:35"
    if missed:
        clock(NOW + timedelta(minutes=5))
        assert work(db) == 1 and notices(db) == []
    assert undo(client, csrf, gone["action_id"]).status_code == 200
    db.expire_all()
    reminder = db.get_one(Reminder, uuid.UUID(made["reminder"]["id"]))
    assert reminder.remind_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=5)
    clock(NOW + timedelta(minutes=5))
    work(db)
    assert notices(db) == ["Back"]


def test_another_users_reminder_does_not_exist(
    db: Session, user: User, other_user: User, convo: Conversation
) -> None:
    theirs = reminders.create_reminder(db, other_user, text="Theirs", remind_at=NOW)
    db.commit()
    assert run(db, user, "list_reminders")["total"] == 0
    out = act(db, user, convo, "delete_reminder", {"id": str(theirs.id)})
    assert out == {"error": "No reminder with that id."}


def test_a_job_that_is_given_up_tells_its_user(db: Session, user: User) -> None:
    broken = enqueue(db, user, kind=reminders.JOB_KIND)  # no reminder_id: the handler fails
    broken.max_attempts = 1
    assert work(db) == 1
    killer = enqueue(db, user, kind="killer")
    killer.status, killer.attempts = "running", killer.max_attempts
    killer.lease_until = datetime(2026, 1, 1, tzinfo=UTC)
    assert work(db) == 0
    assert notices(db) == [
        "The background task “reminder” was stopped. Failed attempts: 1.",
        "The background task “killer” was stopped. Failed attempts: 5.",
    ]


def test_the_bell_lists_and_marks_only_the_users_own_notices(
    client: TestClient, csrf: str, db: Session, user: User, other_user: User
) -> None:
    first = notify(db, user.id, kind="reminder", text="First")
    second = notify(db, user.id, kind="reminder", text="Second")
    first.created_at = second.created_at - timedelta(minutes=1)
    theirs = notify(db, other_user.id, kind="reminder", text="Theirs")
    db.commit()

    body = client.get(NOTIFICATIONS).json()
    assert [n["text"] for n in body["items"]] == ["Second", "First"]
    assert (body["total"], body["unread"]) == (2, 2)

    ids = {"ids": [str(first.id), str(theirs.id)]}
    assert client.post(f"{NOTIFICATIONS}/read", json=ids).status_code == 403
    res = client.post(f"{NOTIFICATIONS}/read", json=ids, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 204
    second.created_at = first.created_at - timedelta(minutes=1)
    db.commit()
    body = client.get(NOTIFICATIONS).json()
    assert body["unread"] == 1
    # Unread ones come first, so none can be left out of the first page by newer read ones.
    assert [(n["text"], n["read_at"] is None) for n in body["items"]] == [
        ("Second", True),
        ("First", False),
    ]
    db.expire_all()
    assert theirs.read_at is None


def test_asking_for_notices_does_not_keep_an_idle_session_alive(
    client: TestClient, csrf: str, db: Session
) -> None:
    session = db.scalars(select(UserSession)).one()
    before = session.last_seen_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    assert client.get(NOTIFICATIONS).status_code == 200
    assert session.last_seen_at == before
    assert client.get("/api/v1/tasks").status_code == 200  # a request of the user does
    assert session.last_seen_at > before
    client.cookies.clear()
    assert client.get(NOTIFICATIONS).status_code == 401


# --- from the page ---------------------------------------------------------------------------

REMINDERS = "/api/v1/reminders"


def test_reminders_are_created_listed_and_deleted_from_the_page(
    client: TestClient, csrf: str, db: Session, other_user: User, clock: Any
) -> None:
    headers = {"X-CSRF-Token": csrf}
    theirs = reminders.create_reminder(db, other_user, text="Theirs", remind_at=NOW)
    db.commit()

    def create(text: str, at: str) -> Any:
        return client.post(REMINDERS, json={"text": text, "at": at}, headers=headers)

    res = create("  Call Ana ", "2026-12-21T09:00")
    assert res.status_code == 201, res.text
    assert (res.json()["text"], res.json()["remind_at"]) == ("Call Ana", "2026-12-21T08:00:00Z")
    assert create("Sooner", "2026-12-20T23:00").status_code == 201
    listed = client.get(REMINDERS).json()
    assert ([r["text"] for r in listed["items"]], listed["total"]) == (["Sooner", "Call Ana"], 2)

    past = create("Late", "2026-12-20T22:29")
    assert (past.status_code, past.json()["error"]["code"]) == (422, "reminder_in_past")
    for text, at in (("", "2027-01-01T09:00"), ("x", "2027-01-01T09:00Z"), ("x", "tomorrow")):
        assert create(text, at).status_code == 422
    assert create("Never", "0001-01-01T00:00").status_code == 422

    url = f"{REMINDERS}/{res.json()['id']}"
    assert client.delete(url).status_code == 403
    assert client.delete(url, headers=headers).status_code == 204
    assert client.delete(url, headers=headers).status_code == 404
    assert client.delete(f"{REMINDERS}/{theirs.id}", headers=headers).status_code == 404
    assert client.get(REMINDERS).json()["total"] == 1
    client.cookies.clear()
    assert client.get(REMINDERS).status_code == 401


def test_an_hour_that_is_repeated_is_the_next_one_to_come() -> None:
    """In Madrid, 2:30 of 25 October 2026 happens at 0:30 and at 1:30 UTC."""
    zone, local = ZoneInfo("Europe/Madrid"), datetime(2026, 10, 25, 2, 30)
    first, second = (datetime(2026, 10, 25, hour, 30, tzinfo=UTC) for hour in (0, 1))
    assert reminders.due_at(local, zone, first - timedelta(hours=1)) == first
    assert reminders.due_at(local, zone, first + timedelta(minutes=5)) == second
    assert reminders.due_at(local, zone, second) is None


def test_every_notice_up_to_the_last_one_seen_is_marked_read(
    client: TestClient, csrf: str, db: Session, user: User, other_user: User
) -> None:
    old = [notify(db, user.id, kind="reminder", text=str(n), link="/") for n in range(3)]
    new = notify(db, user.id, kind="reminder", text="Just arrived")
    theirs = notify(db, other_user.id, kind="reminder", text="Theirs")
    for notice in (*old, theirs):
        notice.created_at = NOW
    new.created_at = NOW + timedelta(seconds=1)
    db.commit()
    seen = client.get(NOTIFICATIONS).json()["items"]
    assert (seen[0]["link"], seen[1]["link"]) == (None, "/")
    body = {"until": seen[1]["created_at"]}
    assert client.post(f"{NOTIFICATIONS}/read-all", json=body).status_code == 403
    res = client.post(f"{NOTIFICATIONS}/read-all", json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 204
    assert client.get(NOTIFICATIONS).json()["unread"] == 1
    db.expire_all()
    assert (new.read_at, theirs.read_at) == (None, None)
