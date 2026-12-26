import io
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import cli
from app.core.config import Settings
from app.modules.events.service import enqueue
from app.modules.users.models import User
from app.modules.users.service import count_users
from tests.conftest import PASSWORD


@pytest.fixture(autouse=True)
def _use_test_db(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    class _Ctx:
        def __init__(self, _: object) -> None: ...

        def __enter__(self) -> Session:
            return db

        def __exit__(self, *args: Any) -> None: ...

    monkeypatch.setattr(cli, "Session", _Ctx)
    monkeypatch.setattr(cli, "get_engine", lambda: None)


def test_create_user_from_env_then_refuses_duplicate(
    monkeypatch: pytest.MonkeyPatch, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(cli.PASSWORD_ENV, PASSWORD)
    args = ["create-user", "--email", "me@example.com", "--name", "Me"]
    assert cli.main(args) == 0
    assert count_users(db) == 1
    assert PASSWORD not in capsys.readouterr().out
    assert cli.main(args) == 2
    assert count_users(db) == 1


def test_create_user_from_stdin_rejects_weak_password(
    monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    monkeypatch.delenv(cli.PASSWORD_ENV, raising=False)
    args = ["create-user", "--email", "a@b.co", "--name", "A", "--password-stdin"]
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert cli.main(args) == 1
    assert count_users(db) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(args) == 0
    assert count_users(db) == 1


def test_failed_jobs_are_listed_and_retried(
    db: Session, user: User, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["list-jobs"]) == 0
    assert "No failed jobs" in capsys.readouterr().out

    job = enqueue(db, user, kind="odd\x1b[2J")
    job.status, job.last_error = "dead", "ValueError"
    db.commit()
    assert cli.main(["list-jobs"]) == 0
    out = capsys.readouterr().out
    assert str(job.id) in out and "ValueError" in out and "\x1b" not in out

    assert cli.main(["retry-job", str(job.id)]) == 0
    db.refresh(job)
    assert job.status == "pending"
    assert cli.main(["retry-job", str(job.id)]) == 1


@pytest.mark.parametrize(
    ("password", "code", "said"),
    [("", 0, "is empty"), (PASSWORD, 1, "must be different")],
)
def test_the_application_role_needs_a_password_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    password: str,
    code: int,
    said: str,
) -> None:
    settings = Settings(
        _env_file=None,
        postgres_password=PASSWORD,
        postgres_app_password=password,
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["protect-database"]) == code
    said_now = capsys.readouterr()
    assert said in said_now.out + said_now.err
    assert PASSWORD not in said_now.out + said_now.err
