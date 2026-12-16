"""Transaction ownership, exercised through the real `get_db` (no dependency override)."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.database.session import Base
from app.main import create_app
from app.modules.tasks import service
from app.modules.tasks.models import Task
from app.modules.users.service import create_initial_user
from tests.conftest import EMAIL, ORIGIN, PASSWORD, login


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr("app.database.session.get_engine", lambda: engine)
    with Session(engine) as db:
        create_initial_user(db, email=EMAIL, password=PASSWORD, display_name="Owner")
        db.commit()
    return engine


@pytest.fixture
def real_client(engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(), headers={"Origin": ORIGIN}, raise_server_exceptions=False) as c:
        yield c


def count(engine: Engine) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(Task)) or 0


def test_request_commits_on_success(real_client: TestClient, engine: Engine) -> None:
    csrf = login(real_client)
    res = real_client.post("/api/v1/tasks", json={"title": "Kept"}, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 201
    assert count(engine) == 1
    assert real_client.get("/api/v1/auth/me").status_code == 200  # login was committed too


def test_failure_after_flush_rolls_everything_back(
    real_client: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    csrf = login(real_client)
    create = service.create_task

    def create_then_fail(*args: Any, **kwargs: Any) -> Task:
        create(*args, **kwargs)  # flushed: the INSERT has been sent
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "create_task", create_then_fail)
    res = real_client.post("/api/v1/tasks", json={"title": "Lost"}, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "internal_error"
    assert count(engine) == 0
    assert real_client.get("/api/v1/tasks").json()["total"] == 0


def test_failed_login_persists_nothing(real_client: TestClient, engine: Engine) -> None:
    from app.modules.auth.models import UserSession

    res = real_client.post("/api/v1/auth/login", json={"email": EMAIL, "password": "wrong-pass"})
    assert res.status_code == 401
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(UserSession)) == 0
