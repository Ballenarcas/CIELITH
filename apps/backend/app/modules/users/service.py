import re
import uuid
from typing import Any

from sqlalchemy import Select, func, select, text
from sqlalchemy.orm import Session

from app.modules.users.models import User, UserSettings
from app.modules.users.passwords import hash_password, validate_new_password

# No dot before the first one of the domain: with only one way to match, it takes linear time.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s]+$")


class UserExistsError(Exception):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    email = normalize_email(email)
    if len(email) > 320 or not _EMAIL_RE.match(email):
        raise ValueError("Invalid email address.")
    return email


def count_users(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


# Arbitrary constant identifying the "create a user" critical section.
_BOOTSTRAP_LOCK_KEY = 0x43494C49  # "CILI"


def _serialize_user_creation(db: Session) -> None:
    """Make concurrent user creations run one at a time.

    A transaction-scoped advisory lock is held until commit/rollback, so a second
    creation blocks, then sees the committed row and is refused cleanly.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _BOOTSTRAP_LOCK_KEY})


def create_initial_user(db: Session, *, email: str, password: str, display_name: str) -> User:
    """Create the first (administrator) user. Refuses if any user already exists.

    The caller commits; the advisory lock is held until then.
    """
    email, display_name = _validate_new_user(email, password, display_name)
    _serialize_user_creation(db)
    if count_users(db) > 0:
        raise UserExistsError("A user already exists; refusing to create another.")
    return _add_user(db, email, password, display_name)


def create_user(db: Session, *, email: str, password: str, display_name: str) -> User:
    """Create an additional account. Refuses an email that is already in use.

    Authorising the creation is the caller's job. The caller commits.
    """
    email, display_name = _validate_new_user(email, password, display_name)
    _serialize_user_creation(db)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise UserExistsError("That email is already registered.")
    return _add_user(db, email, password, display_name)


def _validate_new_user(email: str, password: str, display_name: str) -> tuple[str, str]:
    email = validate_email(email)
    validate_new_password(password)
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 100:
        raise ValueError("Display name must be 1-100 characters.")
    return email, display_name


def _add_user(db: Session, email: str, password: str, display_name: str) -> User:
    user = User(email=email, password_hash=hash_password(password), display_name=display_name)
    db.add(user)
    db.flush()
    db.add(UserSettings(user_id=user.id))
    db.flush()
    return user


def get_settings_for(db: Session, user_id: uuid.UUID) -> UserSettings:
    settings = db.get(UserSettings, user_id)
    if settings is None:
        settings = UserSettings(user_id=user_id)
        db.add(settings)
        db.flush()
    return settings


def update_settings(db: Session, user: User, changes: dict[str, Any]) -> UserSettings:
    settings = get_settings_for(db, user.id)
    for field, value in changes.items():
        setattr(settings, field, value)
    db.flush()
    return settings


def scope_to_owner(
    stmt: Select[*tuple[Any, ...]], owner_column: Any, user: User
) -> Select[*tuple[Any, ...]]:
    """Restrict a query to rows owned by `user`. Use on every query for user-owned tables."""
    return stmt.where(owner_column == user.id)
