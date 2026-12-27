"""Reading the inbox against an IMAP server that speaks over a real socket."""

import imaplib
import logging
import ssl
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app import mail_worker
from app.core.config import Settings
from app.core.time import utcnow
from app.modules.mail import imap
from app.modules.mail.models import Email, Mailbox
from app.modules.notifications.models import Notification
from app.modules.users.models import User
from tests.conftest import EMAIL
from tests.fake_imap import PASSWORD, USERNAME, FakeInbox, serve


class _WithoutTls(imaplib.IMAP4):
    """The real client, except for the encryption: the fake server has no certificate."""

    def __init__(self, host: str, port: int, *, ssl_context: ssl.SSLContext, timeout: float):
        assert ssl_context.check_hostname and ssl_context.verify_mode == ssl.CERT_REQUIRED
        super().__init__(host, port, timeout)


@pytest.fixture
def inbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeInbox]:
    monkeypatch.setattr(imaplib, "IMAP4_SSL", _WithoutTls)
    monkeypatch.setattr(imap, "TIMEOUT_SECONDS", 10.0)
    with serve() as fake:
        yield fake


def message(subject: str, text: str = "Hello") -> bytes:
    return f"From: Ana <ana@example.com>\r\nSubject: {subject}\r\n\r\n{text}\r\n".encode()


def check(db: Session, inbox: FakeInbox, **changes: Any) -> float:
    values: dict[str, Any] = {
        "mail_imap_host": "127.0.0.1",
        "mail_imap_port": inbox.port,
        "mail_username": USERNAME,
        "mail_password": PASSWORD,
        "mail_user_email": EMAIL.upper(),
    }
    db.commit()
    wait = mail_worker.check_once(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False),
        Settings(_env_file=None, **(values | changes)),
    )
    db.expire_all()
    return wait


def subjects(db: Session) -> list[str]:
    return list(db.scalars(select(Email.subject).order_by(Email.uid)))


def notices(db: Session) -> list[str]:
    return list(db.scalars(select(Notification.text)))


def test_reads_only_what_arrives_after_connecting_and_each_once(
    db: Session, user: User, inbox: FakeInbox
) -> None:
    inbox.add(message("Old"))
    assert check(db, inbox) == mail_worker.CHECK_SECONDS
    assert subjects(db) == []
    check(db, inbox)  # `n:*` still answers with the last message
    assert subjects(db) == []
    inbox.add(message("One"))
    inbox.add(message("Two"))
    check(db, inbox)
    check(db, inbox)
    assert subjects(db) == ["One", "Two"]
    email = db.scalars(select(Email)).first()
    assert email is not None
    assert (email.user_id, email.from_address, email.text) == (user.id, "ana@example.com", "Hello")
    assert email.received_at.replace(tzinfo=UTC) == datetime(2026, 12, 1, 9, tzinfo=UTC)
    mailbox = db.scalars(select(Mailbox)).one()
    assert mailbox.last_error is None and mailbox.checked_at is not None


def test_says_whether_it_can_send(db: Session, user: User, inbox: FakeInbox) -> None:
    check(db, inbox, mail_smtp_host="smtp.test")
    assert db.scalars(select(Mailbox.send_from)).one() == USERNAME
    check(db, inbox)
    assert db.scalars(select(Mailbox.send_from)).one() is None


def test_never_changes_the_mailbox(db: Session, user: User, inbox: FakeInbox) -> None:
    check(db, inbox)
    inbox.add(message("One"))
    check(db, inbox)
    assert subjects(db) == ["One"]
    # The server refuses a command it does not know, so this is the whole list.
    assert {" ".join(command.split()[:2]) for command in inbox.commands} == {
        "CAPABILITY",
        f"LOGIN {USERNAME}",
        "EXAMINE INBOX",
        "UID SEARCH",
        "UID FETCH",
        "LOGOUT",
    }


def test_an_empty_inbox_can_be_connected(db: Session, user: User, inbox: FakeInbox) -> None:
    check(db, inbox)
    inbox.add(message("First"))
    check(db, inbox)
    assert subjects(db) == ["First"]


@pytest.mark.parametrize("failure", ["NO", "drop"])
def test_a_message_that_fails_is_read_at_the_next_check(
    db: Session, user: User, inbox: FakeInbox, failure: str
) -> None:
    check(db, inbox)
    inbox.add(message("One"))
    inbox.failing[inbox.add(message("Two"))] = failure
    inbox.add(message("Three"))
    assert check(db, inbox) == mail_worker.CHECK_SECONDS
    assert subjects(db) == ["One"]
    assert db.scalars(select(Mailbox.last_error)).one() == "connection"
    check(db, inbox)
    assert subjects(db) == ["One", "Two", "Three"]
    assert db.scalars(select(Mailbox.last_error)).one() is None


def test_a_message_deleted_meanwhile_is_skipped(
    db: Session, user: User, inbox: FakeInbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    check(db, inbox)
    gone = inbox.add(message("Gone"))
    inbox.add(message("Here"))
    found = imap.Inbox.new_uids

    def then_delete(self: imap.Inbox, after: int) -> list[int]:
        uids = found(self, after)
        inbox.messages.pop(gone, None)
        return uids

    monkeypatch.setattr(imap.Inbox, "new_uids", then_delete)
    check(db, inbox)
    assert subjects(db) == ["Here"]


def test_a_renumbered_inbox_starts_again_and_says_so(
    db: Session, user: User, inbox: FakeInbox
) -> None:
    check(db, inbox)
    inbox.add(message("One"))
    check(db, inbox)
    inbox.uid_validity = 2
    check(db, inbox)
    assert len(notices(db)) == 1 and "renumbered" in notices(db)[0]
    inbox.messages = {1: message("One"), 2: message("New")}
    check(db, inbox)
    assert subjects(db) == ["One", "New"]


def test_a_rejected_password_is_told_once_and_never_logged(
    db: Session, user: User, inbox: FakeInbox, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        for _ in range(2):
            wait = check(db, inbox, mail_password="wrong-password")
            assert wait == mail_worker.REJECTED_SECONDS
    assert len(notices(db)) == 1 and "rejected" in notices(db)[0]
    assert db.scalars(select(Mailbox.last_error)).one() == "auth"
    assert "wrong-password" not in caplog.text and "secret words" not in caplog.text
    check(db, inbox)
    assert db.scalars(select(Mailbox.last_error)).one() is None


def test_a_search_that_fails_is_not_an_empty_inbox(
    db: Session, user: User, inbox: FakeInbox
) -> None:
    check(db, inbox)
    inbox.add(message("New"))
    inbox.search_fails = True
    check(db, inbox)
    assert db.scalars(select(Mailbox.last_error)).one() == "connection"
    inbox.search_fails = False
    check(db, inbox)
    assert subjects(db) == ["New"]


def test_a_server_that_is_down_is_not_a_notice(db: Session, user: User, inbox: FakeInbox) -> None:
    assert check(db, inbox, mail_imap_port=1) == mail_worker.CHECK_SECONDS
    assert notices(db) == []
    assert db.scalars(select(Mailbox.last_error)).one() == "connection"


def test_an_unexpected_error_hides_the_email(
    db: Session,
    user: User,
    inbox: FakeInbox,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    check(db, inbox)
    inbox.add(message("Private"))

    def broken(raw: bytes, **_: object) -> None:
        raise RuntimeError(raw.decode())

    monkeypatch.setattr("app.modules.mail.service.parse", broken)
    check(db, inbox)
    assert "RuntimeError" in caplog.text and "Private" not in caplog.text


def test_nothing_is_read_without_an_active_owner(db: Session, inbox: FakeInbox) -> None:
    check(db, inbox)
    assert inbox.commands == [] and db.scalars(select(Mailbox)).all() == []


def test_the_text_is_erased_after_30_days_and_the_rest_stays(
    db: Session, user: User, inbox: FakeInbox
) -> None:
    check(db, inbox)
    inbox.add(message("Old"))
    inbox.add(message("Recent"))
    check(db, inbox)
    db.execute(
        update(Email)
        .where(Email.subject == "Old")
        .values(created_at=utcnow() - timedelta(days=30, minutes=1))
    )
    check(db, inbox)
    texts = select(Email.subject, Email.text).order_by(Email.uid)
    assert [tuple(row) for row in db.execute(texts)] == [("Old", None), ("Recent", "Hello")]


def test_the_process_refuses_to_start_without_a_mailbox() -> None:
    assert mail_worker.main() == 2
