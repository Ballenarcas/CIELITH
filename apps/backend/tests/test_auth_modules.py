import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.auth.errors import InvalidCredentialsError, RateLimitedError
from app.modules.auth.models import UserSession
from app.modules.auth.rate_limit import LoginRateLimiter
from app.modules.auth.service import (
    LoginResult,
    create_session,
    hash_token,
    login,
    resolve_session,
    revoke_session,
)
from app.modules.users.models import User
from app.modules.users.passwords import hash_password, verify_password
from app.modules.users.service import UserExistsError, create_initial_user, scope_to_owner
from tests.conftest import EMAIL, PASSWORD

SETTINGS = Settings(_env_file=None)


def _login(
    db: Session, password: str = PASSWORD, email: str = EMAIL, ip: str = "1.1.1.1"
) -> LoginResult:
    return login(db, email=email, password=password, client_ip=ip, settings=SETTINGS)


def test_create_user_hashes_password_with_argon2id(user: User) -> None:
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash
    assert user.email == EMAIL
    assert user.is_active


def test_only_one_initial_user(db: Session, user: User) -> None:
    with pytest.raises(UserExistsError):
        create_initial_user(db, email="OTHER@example.com", password=PASSWORD, display_name="X")


@pytest.mark.parametrize(
    ("email", "password", "name"),
    [
        ("not-an-email", PASSWORD, "A"),
        ("a@.example.com", PASSWORD, "A"),
        (EMAIL, "short", "A"),
        (EMAIL, PASSWORD, "  "),
    ],
)
def test_create_user_validates_input(db: Session, email: str, password: str, name: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        create_initial_user(db, email=email, password=password, display_name=name)


def test_password_verification() -> None:
    h = hash_password("a-long-enough-password")
    assert verify_password(h, "a-long-enough-password")
    assert not verify_password(h, "wrong")
    assert not verify_password("not-a-hash", "x")


def test_login_creates_hashed_session(db: Session, user: User) -> None:
    result = _login(db)
    row = db.scalars(select(UserSession)).one()
    assert row.token_hash == hash_token(result.token) != result.token
    assert row.user_id == user.id
    assert row.revoked_at is None


def test_invalid_credentials_are_indistinguishable(db: Session, user: User) -> None:
    for email, pw in [(EMAIL, "wrong-password"), ("nobody@example.com", PASSWORD)]:
        with pytest.raises(InvalidCredentialsError) as exc:
            _login(db, password=pw, email=email)
        assert exc.value.message == "Invalid email or password."


def test_inactive_user_cannot_login_or_use_session(db: Session, user: User) -> None:
    result = _login(db)
    user.is_active = False
    db.commit()
    assert resolve_session(db, result.token, SETTINGS) is None
    with pytest.raises(InvalidCredentialsError):
        _login(db)


def test_session_expiry_idle_and_absolute(db: Session, user: User) -> None:
    now = datetime.now(UTC)
    idle = timedelta(minutes=SETTINGS.session_idle_timeout_minutes)
    ttl = timedelta(minutes=SETTINGS.session_ttl_minutes)

    token, _ = create_session(db, user, SETTINGS, now)
    db.commit()
    assert resolve_session(db, token, SETTINGS, now + timedelta(minutes=5)) is not None
    # Never touched again: idle timeout applies (last_seen was bumped at +5m).
    assert resolve_session(db, token, SETTINGS, now + idle + timedelta(minutes=10)) is None

    token2, _ = create_session(db, user, SETTINGS, now)
    db.commit()
    t = now
    while t < now + ttl:  # kept active the whole time
        t += timedelta(hours=12)
        assert resolve_session(db, token2, SETTINGS, t) is not None or t >= now + ttl
    assert resolve_session(db, token2, SETTINGS, now + ttl + timedelta(minutes=1)) is None


def test_revoked_session_is_rejected(db: Session, user: User) -> None:
    result = _login(db)
    assert resolve_session(db, result.token, SETTINGS) is not None
    revoke_session(db, result.session)
    assert resolve_session(db, result.token, SETTINGS) is None
    assert resolve_session(db, "garbage", SETTINGS) is None


def test_login_rate_limit_blocks_then_reports_retry_after(db: Session, user: User) -> None:
    for _ in range(SETTINGS.login_max_attempts):
        with pytest.raises(InvalidCredentialsError):
            _login(db, password="wrong-password")
    with pytest.raises(RateLimitedError) as exc:
        _login(db)  # even the right password is refused while limited
    assert exc.value.headers is not None
    assert int(exc.value.headers["Retry-After"]) > 0


def test_successful_login_resets_counter(db: Session, user: User) -> None:
    for _ in range(SETTINGS.login_max_attempts - 1):
        with pytest.raises(InvalidCredentialsError):
            _login(db, password="wrong-password")
    _login(db)
    for _ in range(SETTINGS.login_max_attempts - 1):
        with pytest.raises(InvalidCredentialsError):
            _login(db, password="wrong-password")
    _login(db)  # would be 429 had the counter not been reset


def test_rate_limiter_window_expires() -> None:
    clock = [0.0]
    rl = LoginRateLimiter(2, 60, clock=lambda: clock[0])
    rl.record_failure("k")
    rl.record_failure("k")
    assert rl.retry_after("k") > 0
    clock[0] = 61
    assert rl.retry_after("k") == 0


def test_scope_to_owner_filters_rows(db: Session, user: User) -> None:
    other = User(email="b@example.com", password_hash="x", display_name="B")
    db.add(other)
    db.flush()
    _, mine = create_session(db, user, SETTINGS)
    _, theirs = create_session(db, other, SETTINGS)
    db.commit()
    rows = db.scalars(scope_to_owner(select(UserSession), UserSession.user_id, user)).all()
    assert [r.id for r in rows] == [mine.id]
    assert theirs.id not in {r.id for r in rows}
    assert isinstance(rows[0].id, uuid.UUID)
