from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.main import create_app
from app.modules.auth.models import UserSession
from app.modules.users.models import User
from tests.conftest import EMAIL, ORIGIN, PASSWORD, login

LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
BAD = {"email": EMAIL, "password": "wrong-password"}


def test_me_requires_authentication(client: TestClient, user: User) -> None:
    res = client.get(ME)
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "not_authenticated"


def test_login_success_sets_cookie_and_hides_secrets(client: TestClient, user: User) -> None:
    res = client.post(LOGIN, json={"email": " Owner@Example.com ", "password": PASSWORD})
    assert res.status_code == 200
    body = res.json()
    assert body["user"]["email"] == EMAIL
    assert body["settings"] == {
        "timezone": "Europe/Madrid",
        "locale": "es-ES",
        "quiet_start": None,
        "quiet_end": None,
        "briefing_at": None,
        "event_notice_minutes": 15,
    }
    assert body["csrf_token"]
    assert "password" not in res.text
    assert "argon2" not in res.text
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "path=/" in cookie
    assert "; secure" not in cookie  # non-production default
    assert client.get(ME).json()["user"]["id"] == body["user"]["id"]


def test_login_failure_is_generic(client: TestClient, user: User) -> None:
    a = client.post(LOGIN, json=BAD)
    b = client.post(LOGIN, json={**BAD, "email": "nobody@example.com"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()
    assert "set-cookie" not in a.headers


def test_login_rate_limited(client: TestClient, user: User) -> None:
    for _ in range(5):
        assert client.post(LOGIN, json=BAD).status_code == 401
    res = client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    assert res.status_code == 429
    assert res.json()["error"]["code"] == "rate_limited"
    assert int(res.headers["retry-after"]) > 0


def test_login_rejects_foreign_origin(client: TestClient, user: User) -> None:
    res = client.post(
        LOGIN, json={"email": EMAIL, "password": PASSWORD}, headers={"Origin": "https://evil.test"}
    )
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "csrf_failed"
    assert "set-cookie" not in res.headers


def test_logout_requires_csrf_token_and_revokes(
    client: TestClient, user: User, db: Session
) -> None:
    csrf = login(client)
    assert client.post(LOGOUT).status_code == 403
    assert client.post(LOGOUT, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.get(ME).status_code == 200  # rejected attempts did not log out

    assert client.post(LOGOUT, headers={"X-CSRF-Token": csrf}).status_code == 204
    assert db.scalars(select(UserSession)).one().revoked_at is not None
    assert client.get(ME).status_code == 401


def test_replayed_cookie_after_logout_is_rejected(client: TestClient, user: User) -> None:
    csrf = login(client)
    stolen = client.cookies.get("cielith_session")
    assert stolen
    client.post(LOGOUT, headers={"X-CSRF-Token": csrf})
    client.cookies.set("cielith_session", stolen)
    assert client.get(ME).status_code == 401


def test_logout_without_session_is_idempotent(client: TestClient) -> None:
    assert client.post(LOGOUT).status_code == 204


def test_foreign_origin_rejected_on_authenticated_post(client: TestClient, user: User) -> None:
    csrf = login(client)
    res = client.post(LOGOUT, headers={"X-CSRF-Token": csrf, "Origin": "https://evil.test"})
    assert res.status_code == 403
    assert client.get(ME).status_code == 200


def test_expired_session_rejected(client: TestClient, user: User, db: Session) -> None:
    login(client)
    row = db.scalars(select(UserSession)).one()
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.get(ME).status_code == 401


def test_idle_session_rejected(client: TestClient, user: User, db: Session) -> None:
    login(client)
    row = db.scalars(select(UserSession)).one()
    row.last_seen_at = datetime.now(UTC) - timedelta(days=2)
    db.commit()
    assert client.get(ME).status_code == 401


def test_inactive_user_session_rejected(client: TestClient, user: User, db: Session) -> None:
    login(client)
    user.is_active = False
    db.commit()
    assert client.get(ME).status_code == 401


def test_production_cookie_is_secure_and_host_prefixed(
    monkeypatch: pytest.MonkeyPatch, db: Session, user: User
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_COOKIE_SAMESITE", "strict")
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, base_url="https://testserver", headers={"Origin": ORIGIN}) as c:
        res = c.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    cookie = res.headers["set-cookie"]
    assert cookie.startswith("__Host-cielith_session=")
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie


def test_production_rejects_insecure_cookie_setting() -> None:
    with pytest.raises(ValueError, match="SESSION_COOKIE_SECURE"):
        Settings(environment="production", session_cookie_secure=False, _env_file=None)


# --- a lost device ---------------------------------------------------------------------------

NEW = PASSWORD + " and more"


@pytest.fixture
def phone(client: TestClient, user: User) -> TestClient:
    """Another device of the owner."""
    other = TestClient(client.app, headers={"Origin": ORIGIN})
    login(other)
    return other


def test_signing_out_the_other_devices_keeps_only_this_one(
    client: TestClient, csrf: str, phone: TestClient, other_user: User, db: Session
) -> None:
    theirs = UserSession(
        user_id=other_user.id,
        token_hash="theirs",
        csrf_token="x",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    db.add(theirs)
    db.commit()
    url = "/api/v1/auth/sign-out-others"
    assert client.post(url).status_code == 403  # without the CSRF token
    assert client.post(url, headers={"X-CSRF-Token": csrf}).status_code == 204
    assert (client.get(ME).status_code, phone.get(ME).status_code) == (200, 401)
    db.expire_all()
    assert theirs.revoked_at is None


def test_the_password_changes_and_the_other_devices_sign_out(
    client: TestClient, csrf: str, phone: TestClient
) -> None:
    res = client.post(
        "/api/v1/auth/password",
        json={"current": PASSWORD, "new": NEW},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 204, res.text
    assert (client.get(ME).status_code, phone.get(ME).status_code) == (200, 401)
    old = {"email": EMAIL, "password": PASSWORD}
    assert phone.post(LOGIN, json=old).status_code == 401
    login(phone, NEW)


def test_a_wrong_current_password_changes_nothing_and_is_limited(
    client: TestClient, csrf: str, phone: TestClient
) -> None:
    def change(current: str, new: str = NEW) -> tuple[int, str]:
        body = {"current": current, "new": new}
        headers = {"X-CSRF-Token": csrf}
        res = client.post("/api/v1/auth/password", json=body, headers=headers)
        return res.status_code, res.json()["error"]["code"]

    assert change(PASSWORD, "short") == (422, "validation_error")
    # Not a 401: the page would take it for the end of the session.
    assert [change("wrong") for _ in range(5)] == [(422, "wrong_password")] * 5
    assert change(PASSWORD) == (429, "rate_limited")
    assert phone.get(ME).status_code == 200
    login(client)  # the old one still works
