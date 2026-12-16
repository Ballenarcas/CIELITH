from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.tasks import service as tasks
from app.modules.users.models import User

SEARCH = "/api/v1/search"


def test_search_needs_a_session(client: TestClient) -> None:
    assert client.get(SEARCH, params={"q": "x"}).status_code == 401


def test_search_finds_only_the_users_tasks_and_caps_them(
    client: TestClient, csrf: str, db: Session, user: User, other_user: User
) -> None:
    task = tasks.create_task(db, user, title="Buy GARDEN hose")
    tasks.create_task(db, user, title="Unrelated")
    tasks.create_task(db, other_user, title="Their garden")

    assert client.get(SEARCH, params={"q": " garden "}).json()["items"] == [
        {"type": "task", "id": str(task.id), "title": "Buy GARDEN hose", "detail": "todo"}
    ]
    for i in range(7):
        tasks.create_task(db, user, title=f"garden chore {i}")
    assert len(client.get(SEARCH, params={"q": "garden"}).json()["items"]) == 5

    assert client.get(SEARCH, params={"q": "   "}).json() == {"items": []}
    assert client.get(SEARCH).status_code == 422
    assert client.get(SEARCH, params={"q": "x" * 121}).status_code == 422
