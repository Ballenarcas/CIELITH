from collections.abc import Iterator
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai import calendar
from app.ai import models as _ai_models  # noqa: F401
from app.ai.orchestrator import active_turns, get_request_limiter
from app.ai.providers.registry import get_provider_registry
from app.core.config import get_settings
from app.database.session import Base, get_db, get_session_opener
from app.main import create_app
from app.modules.audit import models as _audit_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.auth.service import get_login_limiter
from app.modules.conversations import models as _conversation_models  # noqa: F401
from app.modules.mail import models as _mail_models  # noqa: F401
from app.modules.memories import models as _memory_models  # noqa: F401
from app.modules.notifications import models as _notification_models  # noqa: F401
from app.modules.push import models as _push_models  # noqa: F401
from app.modules.reminders import models as _reminder_models  # noqa: F401
from app.modules.tasks import models as _task_models  # noqa: F401
from app.modules.users import models as _user_models  # noqa: F401
from app.modules.users.models import User
from app.modules.users.passwords import hash_password
from app.modules.users.service import create_initial_user

EMAIL = "owner@example.com"
PASSWORD = "correct horse battery"
ORIGIN = "http://localhost:5173"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key in ("SESSION_COOKIE_SECURE", "SESSION_COOKIE_SAMESITE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    calendar._kept.clear()
    # Closed unless a test opens it, whatever the developer's .env holds.
    monkeypatch.setenv("REGISTRATION_CODE", "")
    # Tests never use real provider credentials, whatever the developer's .env holds.
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "")
    for key in (
        "DEMO_MODE",
        "AI_DEFAULT_PROVIDER",
        "AI_PRICING_FILE",
        "AI_MONTHLY_BUDGET_EUR",
        "AI_REQUESTS_PER_MINUTE",
    ):
        monkeypatch.delenv(key, raising=False)
    # Set, not deleted: a blank variable beats the developer's .env, so costs never depend on it.
    for key in ("AI_USD_TO_EUR", "AI_USD_TO_EUR_AS_OF", "AI_FX_MARGIN"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("AI_FX_MAX_AGE_DAYS", "30")
    # The calendar link is a credential: tests never read the developer's.
    for key in ("CALENDAR_ICS_URL", "CALENDAR_ICS_USER_EMAIL"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("PUSH_PRIVATE_KEY", "")
    for key in ("IMAP_HOST", "SMTP_HOST", "USERNAME", "PASSWORD", "USER_EMAIL"):
        monkeypatch.setenv(f"MAIL_{key}", "")
    caches = (get_settings, get_login_limiter, get_provider_registry, get_request_limiter)
    for cache in caches:
        cache.cache_clear()
    active_turns._started.clear()
    yield
    for cache in caches:
        cache.cache_clear()
    active_turns._started.clear()


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        yield session


@pytest.fixture
def user(db: Session) -> User:
    return create_initial_user(db, email=EMAIL, password=PASSWORD, display_name="Owner")


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    # Streamed replies open their own session; in tests that is the shared one.
    app.dependency_overrides[get_session_opener] = lambda: lambda: nullcontext(db)
    with TestClient(app, headers={"Origin": ORIGIN}) as c:
        yield c


def login(client: TestClient, password: str = PASSWORD, email: str = EMAIL) -> str:
    """Log in and return the CSRF token."""
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return str(res.json()["csrf_token"])


@pytest.fixture
def csrf(client: TestClient, user: User) -> str:
    """Log the owner in; returns the CSRF token for unsafe requests."""
    return login(client)


@pytest.fixture
def other_user(db: Session, user: User) -> User:
    other = User(email="other@example.com", password_hash=hash_password("x" * 12), display_name="O")
    db.add(other)
    db.commit()
    return other
