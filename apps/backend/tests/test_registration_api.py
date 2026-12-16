import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.modules.users.models import User
from tests.conftest import EMAIL

REGISTER = "/api/v1/auth/register"
STATUS = "/api/v1/auth/registration"
CODE = "invite-code-for-tests"
NEW = {
    "email": " New@Example.com ",
    "password": "another long password",
    "display_name": " New Person ",
    "code": CODE,
}


@pytest.fixture
def open_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REGISTRATION_CODE", CODE)
    get_settings.cache_clear()


def emails(db: Session) -> set[str]:
    return set(db.scalars(select(User.email)))


def test_registration_is_closed_by_default(client: TestClient, db: Session) -> None:
    assert client.get(STATUS).json() == {"open": False}
    res = client.post(REGISTER, json=NEW)
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "registration_closed"
    assert emails(db) == set()


@pytest.mark.usefixtures("open_registration")
def test_register_creates_account_and_signs_in(client: TestClient, user: User, db: Session) -> None:
    assert client.get(STATUS).json() == {"open": True}
    res = client.post(REGISTER, json=NEW)
    assert res.status_code == 201
    assert res.json()["user"]["email"] == "new@example.com"
    assert res.json()["user"]["display_name"] == "New Person"
    assert res.json()["csrf_token"]
    assert "argon2" not in res.text
    assert CODE not in res.text
    assert "httponly" in res.headers["set-cookie"].lower()
    assert client.get("/api/v1/auth/me").json()["user"]["email"] == "new@example.com"
    assert emails(db) == {EMAIL, "new@example.com"}


@pytest.mark.usefixtures("open_registration")
def test_wrong_code_creates_nothing_and_is_rate_limited(client: TestClient, db: Session) -> None:
    for _ in range(5):
        res = client.post(REGISTER, json={**NEW, "code": "wrong"})
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "invalid_registration_code"
        assert "set-cookie" not in res.headers
    res = client.post(REGISTER, json=NEW)
    assert res.status_code == 429
    assert int(res.headers["retry-after"]) > 0
    assert emails(db) == set()


@pytest.mark.usefixtures("open_registration")
def test_taken_email_is_refused_only_to_a_code_holder(client: TestClient, user: User) -> None:
    taken = {**NEW, "email": EMAIL}
    res = client.post(REGISTER, json={**taken, "code": "wrong"})
    assert res.json()["error"]["code"] == "invalid_registration_code"
    res = client.post(REGISTER, json=taken)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "email_taken"


@pytest.mark.usefixtures("open_registration")
@pytest.mark.parametrize(
    "change",
    [{"password": "short"}, {"email": "not-an-email"}, {"display_name": "   "}],
)
def test_register_validates_input(client: TestClient, db: Session, change: dict[str, str]) -> None:
    res = client.post(REGISTER, json={**NEW, **change})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "validation_error"
    assert emails(db) == set()


@pytest.mark.usefixtures("open_registration")
def test_register_rejects_foreign_origin(client: TestClient, db: Session) -> None:
    res = client.post(REGISTER, json=NEW, headers={"Origin": "https://evil.test"})
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "csrf_failed"
    assert emails(db) == set()


def test_short_registration_code_is_refused_without_echoing_it() -> None:
    with pytest.raises(ValueError) as error:
        Settings(registration_code="too-short")
    assert "at least 16" in str(error.value)
    assert "too-short" not in str(error.value)
