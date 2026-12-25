import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.tasks import service
from app.modules.tasks.models import TaskPriority, TaskStatus
from app.modules.users.models import User

URL = "/api/v1/tasks"


def create(client: TestClient, csrf: str, **body: Any) -> dict[str, Any]:
    res = client.post(URL, json={"title": "Write report", **body}, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 201, res.text
    data: dict[str, Any] = res.json()
    return data


def test_create_defaults(client: TestClient, csrf: str) -> None:
    task = create(client, csrf, title="  Buy milk ", description=" ")
    assert task["title"] == "Buy milk"
    assert task["description"] is None
    assert (task["status"], task["priority"]) == ("todo", "medium")
    assert task["due_date"] is None
    assert task["completed_at"] is None
    assert "user_id" not in task


def test_completion_timestamp_follows_status(client: TestClient, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}
    task = create(client, csrf)
    url = f"{URL}/{task['id']}"

    done = client.patch(url, json={"status": "done"}, headers=headers).json()
    assert done["status"] == "done" and done["completed_at"] is not None

    # Editing a done task does not move its completion time.
    again = client.patch(url, json={"status": "done", "title": "x"}, headers=headers).json()
    assert again["completed_at"] == done["completed_at"]

    reopened = client.patch(url, json={"status": "in_progress"}, headers=headers).json()
    assert reopened["status"] == "in_progress" and reopened["completed_at"] is None

    assert create(client, csrf, status="done")["completed_at"] is not None


def test_update_clear_and_delete(client: TestClient, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}
    task = create(client, csrf, due_date="2026-11-20", description="Draft", priority="high")
    url = f"{URL}/{task['id']}"
    assert client.get(url).json() == task

    res = client.patch(url, json={"due_date": None, "description": None}, headers=headers)
    assert res.status_code == 200
    updated = res.json()
    assert updated["due_date"] is None and updated["description"] is None
    assert updated["priority"] == "high"  # untouched fields are kept

    assert client.delete(url, headers=headers).status_code == 204
    assert client.get(url).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"title": "  "},
        {"title": "x" * 201},
        {"title": "ok", "status": "blocked"},
        {"title": "ok", "priority": "urgent"},
        {"title": "ok", "due_date": "tomorrow"},
        {"title": "ok", "project_id": str(uuid.uuid4())},  # retired
        {"title": "ok", "completed_at": "2026-01-01T00:00:00Z"},
        {"title": "ok", "user_id": str(uuid.uuid4())},
    ],
)
def test_create_validation(client: TestClient, csrf: str, body: dict[str, Any]) -> None:
    res = client.post(URL, json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("body", [{"title": None}, {"status": None}, {"priority": None}])
def test_update_rejects_null_for_required_fields(
    client: TestClient, csrf: str, body: dict[str, Any]
) -> None:
    task = create(client, csrf)
    res = client.patch(f"{URL}/{task['id']}", json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422


def test_requires_authentication_and_csrf(client: TestClient, user: User) -> None:
    some = f"{URL}/{uuid.uuid4()}"
    for res in (client.get(URL), client.post(URL, json={"title": "x"}), client.delete(some)):
        assert res.status_code == 401
    from tests.conftest import login

    login(client)
    assert client.post(URL, json={"title": "x"}).status_code == 403
    assert client.get(URL).json()["total"] == 0


def test_foreign_tasks_are_invisible(
    client: TestClient, csrf: str, db: Session, other_user: User
) -> None:
    headers = {"X-CSRF-Token": csrf}
    their_task = service.create_task(db, other_user, title="Secret")
    url = f"{URL}/{their_task.id}"

    assert client.get(URL).json()["total"] == 0
    for res in (
        client.get(url),
        client.patch(url, json={"title": "Hijacked"}, headers=headers),
        client.delete(url, headers=headers),
    ):
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "not_found"

    db.refresh(their_task)
    assert their_task.title == "Secret"


def test_list_filters_and_order(client: TestClient, csrf: str, db: Session, user: User) -> None:
    today = date(2026, 11, 12)
    base = datetime(2026, 1, 1, tzinfo=UTC)

    def add(title: str, i: int, **kw: Any) -> None:
        task = service.create_task(db, user, title=title, **kw)
        task.created_at = base + timedelta(minutes=i)
        if task.completed_at:
            task.completed_at = base + timedelta(hours=i)

    add("overdue", 0, due_date=today - timedelta(days=2))
    add("today low", 1, due_date=today, priority=TaskPriority.LOW)
    add("today high", 2, due_date=today, priority=TaskPriority.HIGH)
    add("next week", 3, due_date=today + timedelta(days=6))
    add("someday old", 4)
    add("someday new", 5)
    add("done early", 6, status=TaskStatus.DONE, due_date=today)
    add("done late", 7, status=TaskStatus.DONE)
    db.flush()

    def titles(**params: Any) -> list[str]:
        res = client.get(URL, params=params)
        assert res.status_code == 200, res.text
        return [t["title"] for t in res.json()["items"]]

    assert titles() == [
        "overdue",
        "today high",
        "today low",
        "next week",
        "someday new",
        "someday old",
        "done late",
        "done early",
    ]
    assert titles(open=True, due_to=str(today)) == ["overdue", "today high", "today low"]
    assert titles(open=True, due_from=str(today + timedelta(days=1))) == ["next week"]
    assert titles(status="done") == ["done late", "done early"]
    assert titles(q="SOMEDAY") == ["someday new", "someday old"]
    assert titles(q="%") == []

    page = client.get(URL, params={"limit": 2, "offset": 1}).json()
    assert [t["title"] for t in page["items"]] == ["today high", "today low"]
    assert (page["total"], page["limit"], page["offset"]) == (8, 2, 1)
    for bad in ({"limit": 0}, {"limit": 101}, {"due_to": "x"}, {"status": "nope"}):
        assert client.get(URL, params=bad).status_code == 422


def test_the_tasks_in_progress_can_join_a_range_of_dates(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    for title, status, due in (
        ("today", "todo", date(2026, 12, 26)),
        ("started, no date", "in_progress", None),
        ("started, later", "in_progress", date(2027, 1, 9)),
        ("later", "todo", date(2027, 1, 9)),
        ("undated", "todo", None),
        ("done", "done", date(2026, 12, 26)),
    ):
        made = service.create_task(db, user, title=title, due_date=due)
        service.update_task(db, user, made.id, {"status": status})
    db.commit()
    query = {"open": "true", "due_to": "2026-12-26"}

    def titles(**more: str) -> list[str]:
        res = client.get("/api/v1/tasks", params=query | more)
        return [task["title"] for task in res.json()["items"]]

    assert titles() == ["today"]
    assert titles(or_in_progress="true") == ["today", "started, later", "started, no date"]


def test_service_rejects_non_updatable_fields(db: Session, user: User) -> None:
    task = service.create_task(db, user, title="A")
    with pytest.raises(ValueError, match="completed_at"):
        service.update_task(db, user, task.id, {"completed_at": None})
