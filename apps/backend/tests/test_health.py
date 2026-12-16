from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.database.session import get_db
from app.main import app


def _client(session: MagicMock) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def healthy() -> Iterator[TestClient]:
    yield from _client(MagicMock())


@pytest.fixture
def broken() -> Iterator[TestClient]:
    session = MagicMock()
    session.execute.side_effect = OperationalError("stmt", {}, Exception("secret-host:5432"))
    yield from _client(session)


@pytest.mark.parametrize("path", ["/health", "/api/v1/health"])
def test_health_ok(healthy: TestClient, path: str) -> None:
    res = healthy.get(path)
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "database": "up"}


def test_health_db_down_returns_503_without_leaking(broken: TestClient) -> None:
    res = broken.get("/health")
    assert res.status_code == 503
    assert res.json() == {"status": "degraded", "database": "down"}
    assert "secret-host" not in res.text


def test_unknown_route_uses_error_envelope(healthy: TestClient) -> None:
    res = healthy.get("/nope")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "http_error"
