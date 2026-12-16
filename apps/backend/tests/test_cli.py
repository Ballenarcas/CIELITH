import io
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import cli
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
