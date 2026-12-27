import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.time import utcnow
from app.modules.auth.errors import (
    EmailTakenError,
    InvalidCredentialsError,
    InvalidRegistrationCodeError,
    RateLimitedError,
    RegistrationClosedError,
    WrongPasswordError,
)
from app.modules.auth.models import UserSession
from app.modules.auth.rate_limit import LoginRateLimiter
from app.modules.push.models import PushDevice
from app.modules.users.models import User
from app.modules.users.passwords import (
    hash_password,
    needs_rehash,
    validate_new_password,
    verify_dummy,
    verify_password,
)
from app.modules.users.service import UserExistsError, create_user, normalize_email

# How often last_seen_at is written, to avoid a write on every request.
_TOUCH_INTERVAL = timedelta(minutes=1)
# Expired/revoked rows are kept this long for debugging, then purged on login.
_PURGE_AFTER = timedelta(days=1)

_GENERIC_LOGIN_ERROR = "Invalid email or password."


@dataclass(frozen=True)
class LoginResult:
    token: str  # raw cookie value; never stored
    session: UserSession
    user: User


@lru_cache
def get_login_limiter() -> LoginRateLimiter:
    s = get_settings()
    return LoginRateLimiter(s.login_max_attempts, s.login_window_seconds)


def _aware(value: datetime) -> datetime:
    # Some backends (SQLite in tests) return naive datetimes; we always store UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def hash_token(token: str) -> str:
    # Tokens carry 256 bits of entropy, so a fast hash is sufficient (no brute force).
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_match(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def create_session(
    db: Session, user: User, settings: Settings, now: datetime | None = None
) -> tuple[str, UserSession]:
    now = now or utcnow()
    token = secrets.token_urlsafe(32)
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_token=secrets.token_urlsafe(32),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(minutes=settings.session_ttl_minutes),
    )
    db.add(session)
    db.flush()
    return token, session


def login(
    db: Session,
    *,
    email: str,
    password: str,
    client_ip: str,
    settings: Settings,
    now: datetime | None = None,
) -> LoginResult:
    """Authenticate and open a session. All failures look identical to the caller."""
    now = now or utcnow()
    email = normalize_email(email)
    limiter = get_login_limiter()
    keys = (f"ip:{client_ip}", f"email:{email}")

    wait = limiter.retry_after(*keys)
    if wait:
        raise RateLimitedError(
            "Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )

    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        verify_dummy(password)
        valid = False
    else:
        valid = verify_password(user.password_hash, password) and user.is_active

    if user is None or not valid:
        limiter.record_failure(*keys)
        raise InvalidCredentialsError(_GENERIC_LOGIN_ERROR)

    limiter.reset(*keys)
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    db.execute(delete(UserSession).where(UserSession.expires_at < now - _PURGE_AFTER))
    token, session = create_session(db, user, settings, now)
    return LoginResult(token=token, session=session, user=user)


def register(
    db: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    code: str,
    client_ip: str,
    settings: Settings,
) -> LoginResult:
    """Create an account for someone who holds the registration code and open a session.

    The code is checked before the email, so only a code holder can learn that an
    email is taken. Wrong codes are rate limited per client IP.
    """
    if not settings.registration_code:
        raise RegistrationClosedError("Registration is closed.")
    limiter = get_login_limiter()
    key = f"register-ip:{client_ip}"
    wait = limiter.retry_after(key)
    if wait:
        raise RateLimitedError(
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    if not tokens_match(code, settings.registration_code):
        limiter.record_failure(key)
        raise InvalidRegistrationCodeError("Invalid registration code.")
    try:
        user = create_user(db, email=email, password=password, display_name=display_name)
    except UserExistsError:
        raise EmailTakenError("That email is already registered.") from None
    token, session = create_session(db, user, settings)
    return LoginResult(token=token, session=session, user=user)


def resolve_session(
    db: Session,
    token: str,
    settings: Settings,
    now: datetime | None = None,
    *,
    touch: bool = True,
) -> tuple[User, UserSession] | None:
    """Return the user and session for a valid cookie token, else None.

    `touch=False` is for requests the page repeats by itself: they are not activity, so they
    do not keep an idle session alive.
    """
    now = now or utcnow()
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == hash_token(token))
    ).first()
    if row is None:
        return None
    session, user = row
    if session.revoked_at is not None or not user.is_active:
        return None
    if _aware(session.expires_at) <= now:
        return None
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    last_seen = _aware(session.last_seen_at)
    if last_seen + idle <= now:
        return None
    if touch and now - last_seen >= _TOUCH_INTERVAL:
        session.last_seen_at = now
        # The one commit inside a service: it runs before any business logic, and the
        # touch must persist on read-only requests that never commit.
        db.commit()
    return user, session


def revoke_session(db: Session, session: UserSession, now: datetime | None = None) -> None:
    if session.revoked_at is None:
        session.revoked_at = now or utcnow()
        db.execute(delete(PushDevice).where(PushDevice.session_id == session.id))
        db.flush()


def revoke_other_sessions(db: Session, session: UserSession, now: datetime | None = None) -> None:
    """Sign out every other device of the user, a lost one too, and stop their notices."""
    db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == session.user_id,
            UserSession.id != session.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now or utcnow())
    )
    db.execute(
        delete(PushDevice).where(
            PushDevice.user_id == session.user_id,
            # Without a session: it expired, and the device still gets notices.
            or_(PushDevice.session_id.is_(None), PushDevice.session_id != session.id),
        )
    )
    db.flush()


def change_password(
    db: Session, user: User, session: UserSession, *, current: str, new: str
) -> None:
    """It asks for the current one: an unlocked device must not be enough. Others sign out."""
    limiter = get_login_limiter()
    key = f"password:{user.id}"
    wait = limiter.retry_after(key)
    if wait:
        raise RateLimitedError(
            "Too many failed attempts. Try again later.", headers={"Retry-After": str(wait)}
        )
    if not verify_password(user.password_hash, current):
        limiter.record_failure(key)
        raise WrongPasswordError("The current password is not right.")
    limiter.reset(key)
    validate_new_password(new)
    user.password_hash = hash_password(new)
    revoke_other_sessions(db, session)


def revoke_all_sessions(db: Session, user_id: object, now: datetime | None = None) -> None:
    now = now or utcnow()
    for s in db.scalars(
        select(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    ):
        s.revoked_at = now
    db.execute(delete(PushDevice).where(PushDevice.user_id == user_id))
    db.flush()
