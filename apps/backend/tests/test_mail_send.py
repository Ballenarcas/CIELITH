"""Sending: only what the owner approved, only to the sender, and at most once."""

import logging
import smtplib
import ssl
from collections.abc import Iterator
from datetime import timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app import mail_worker
from app.core.config import Settings
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.audit.models import AuditEntry
from app.modules.mail import service, smtp
from app.modules.mail.models import APPROVAL_TTL, SENDING_MAX, Email, Mailbox, Reply
from app.modules.notifications.models import Notification
from app.modules.users.models import User
from app.modules.users.service import create_user
from tests.conftest import EMAIL
from tests.conftest import PASSWORD as ACCOUNT_PASSWORD
from tests.fake_imap import PASSWORD, USERNAME
from tests.fake_smtp import FakeOutbox, serve
from tests.test_mail_api import add_email, add_mailbox

ACCOUNT = f"{USERNAME}@imap.test"
TEXT = "Hola Ana:\n\nEl viernes, sí.\n.\nRobin"


class _WithoutTls(smtplib.SMTP):
    """The real client, except for the encryption: the fake server has no certificate."""

    def __init__(self, host: str, port: int, *, timeout: float, context: ssl.SSLContext):
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        super().__init__(host, port, local_hostname="test", timeout=timeout)


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOutbox]:
    with serve() as fake:
        monkeypatch.setattr(smtplib, "SMTP_SSL", _WithoutTls)
        monkeypatch.setattr(smtp, "TLS_PORT", fake.port)
        monkeypatch.setattr(smtp, "TIMEOUT_SECONDS", 10.0)
        yield fake


@pytest.fixture
def mailbox(db: Session, user: User) -> Mailbox:
    row = add_mailbox(db, user, ACCOUNT)
    row.send_from = USERNAME
    db.commit()
    return row


def url(email: Email, what: str = "reply") -> str:
    return f"/api/v1/mail/emails/{email.id}/{what}"


def drafted(db: Session, user: User, mailbox: Mailbox, text: str = TEXT, **changes: Any) -> Email:
    email = add_email(db, user, **({"mailbox_id": mailbox.id} | changes))
    service.save_draft(db, user, email.id, text)
    db.commit()
    return email


def approve(client: TestClient, csrf: str, email: Email, args_hash: str | None = None) -> Any:
    if args_hash is None:
        args_hash = client.get(url(email)).json()["args_hash"]
    return client.post(url(email), json={"args_hash": args_hash}, headers={"X-CSRF-Token": csrf})


def work(db: Session, outbox: FakeOutbox, **changes: Any) -> float:
    values: dict[str, Any] = {
        "mail_imap_host": "imap.test",
        "mail_username": USERNAME,
        "mail_password": PASSWORD,
        "mail_user_email": EMAIL,
        "mail_smtp_host": "127.0.0.1",
        "mail_smtp_port": outbox.port,
    }
    db.commit()
    wait = mail_worker.send_once(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False),
        Settings(_env_file=None, **(values | changes)),
    )
    db.expire_all()
    return wait


def shown(client: TestClient, email: Email) -> list[tuple[str, str | None]]:
    detail = client.get(f"/api/v1/mail/emails/{email.id}").json()
    return [(reply["status"], reply["error"]) for reply in detail["replies"]]


def outcomes(db: Session) -> list[tuple[str, str]]:
    entries = db.scalars(select(AuditEntry).order_by(AuditEntry.seq))
    return [(entry.actor, entry.outcome) for entry in entries]


def notices(db: Session) -> list[str]:
    return list(db.scalars(select(Notification.text)))


def received(raw: bytes) -> EmailMessage:
    return message_from_bytes(raw, policy=policy.default)


def test_sends_exactly_what_was_approved_once(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    outlook = f"<{'A' * 50}@{'B' * 40}.outlook.com>"
    email = drafted(
        db, user, mailbox, subject="Día", message_id=outlook, reference_ids="<1@x> broken <2@x>"
    )
    seen = client.get(url(email)).json()
    assert (seen["sender"], seen["recipient"]) == (USERNAME, "ana@example.com")
    assert (seen["subject"], seen["text"]) == ("Re: Día", TEXT)
    assert work(db, outbox) == mail_worker.SEND_SECONDS  # nothing leaves without approval

    res = approve(client, csrf, email, seen["args_hash"])
    assert (res.status_code, res.json()["status"]) == (202, "approved")
    assert outbox.messages == []
    assert work(db, outbox) == 0
    assert work(db, outbox) == mail_worker.SEND_SECONDS

    (raw,) = outbox.messages
    message = received(raw)
    assert outbox.recipients == ["<ana@example.com>"]
    assert message["To"] == "ana@example.com" and message["Subject"] == "Re: Día"
    assert message["From"] == f"{user.display_name} <{USERNAME}>"
    assert message.get_content().replace("\r\n", "\n").strip() == TEXT
    # Whole, on its own line: an encoded identifier would break the thread.
    assert f"In-Reply-To: {outlook}\r\n".encode() in raw
    assert f"References: <1@x>\r\n <2@x>\r\n {outlook}\r\n".encode() in raw

    detail = client.get(f"/api/v1/mail/emails/{email.id}").json()
    assert detail["draft"] is None
    assert [(r["status"], r["text"]) for r in detail["replies"]] == [("sent", TEXT)]
    assert outcomes(db) == [("owner", "approved"), ("assistant", "executed")]
    assert audit.verify(db)[1] is None
    assert notices(db) == []
    assert approve(client, csrf, email, seen["args_hash"]).json()["error"]["code"] == "no_draft"


@pytest.mark.parametrize(
    ("failing", "expected"),
    [
        ("auth", ("failed", "auth")),
        ("rcpt", ("failed", "rejected")),
        ("data", ("failed", "rejected")),
        ("drop", ("review", None)),
        ("garbage", ("review", None)),
        ("quit", ("sent", None)),
    ],
)
def test_a_failure_is_never_retried_and_doubt_goes_to_review(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    outbox: FakeOutbox,
    caplog: pytest.LogCaptureFixture,
    failing: str,
    expected: tuple[str, str | None],
) -> None:
    email = drafted(db, user, mailbox)
    first = client.get(url(email)).json()["args_hash"]
    assert approve(client, csrf, email, first).status_code == 202
    outbox.failing = failing
    with caplog.at_level(logging.INFO):
        work(db, outbox)
    outbox.failing = ""
    tried = len(outbox.messages)
    work(db, outbox)
    assert len(outbox.messages) == tried
    assert shown(client, email) == [expected]
    assert len(notices(db)) == (expected[0] != "sent")
    for private in (PASSWORD, TEXT[:8], "secret words", "ana@example.com"):
        assert private not in caplog.text
    if expected[0] == "sent":
        return
    assert db.scalars(select(Notification.link)).all() == [f"/mail/{email.id}"]

    # The draft is still there, and the same words need a new approval.
    assert approve(client, csrf, email, first).json()["error"]["code"] == "reply_changed"
    assert approve(client, csrf, email).status_code == 202
    work(db, outbox)
    assert len(outbox.messages) == tried + 1
    assert shown(client, email) == [("sent", None), expected]


def test_never_signs_in_without_encryption(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    outbox: FakeOutbox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(smtp, "TLS_PORT", 465)  # so this port must offer STARTTLS, and does not
    monkeypatch.setattr(smtplib.SMTP, "login", lambda *_: pytest.fail("signed in"))
    email = drafted(db, user, mailbox)
    approve(client, csrf, email)
    work(db, outbox)
    assert shown(client, email) == [("failed", "connection")]
    assert outbox.messages == []


def test_a_changed_draft_is_not_sent_and_leaves_a_trace(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    seen = client.get(url(email)).json()["args_hash"]
    service.save_draft(db, user, email.id, "Something else")
    db.commit()
    res = approve(client, csrf, email, seen)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "reply_changed")
    work(db, outbox)
    assert outbox.messages == [] and shown(client, email) == []
    assert outcomes(db) == [("owner", "blocked")]


def test_nothing_changes_while_it_is_being_sent(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox
) -> None:
    email = drafted(db, user, mailbox)
    seen = client.get(url(email)).json()["args_hash"]
    assert approve(client, csrf, email, seen).status_code == 202
    headers = {"X-CSRF-Token": csrf}
    for res in (
        approve(client, csrf, email, seen),
        client.put(url(email, "draft"), json={"text": "Other"}, headers=headers),
        client.post(url(email, "draft"), json={}, headers=headers),
        client.delete(url(email, "draft"), headers=headers),
    ):
        assert (res.status_code, res.json()["error"]["code"]) == (409, "reply_in_progress")


def test_an_old_approval_expires_and_can_be_given_again(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    approve(client, csrf, email)
    db.execute(update(Reply).values(updated_at=utcnow() - APPROVAL_TTL))
    db.commit()
    assert shown(client, email) == [("failed", "expired")]  # also with no process running
    assert approve(client, csrf, email).status_code == 202
    work(db, outbox)
    assert len(outbox.messages) == 1
    assert shown(client, email) == [("sent", None), ("failed", "expired")]


def test_one_left_half_way_is_for_the_owner_to_check(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    approve(client, csrf, email)
    db.execute(update(Reply).values(status="sending", updated_at=utcnow()))
    work(db, outbox)
    assert shown(client, email) == [("sending", None)]
    db.execute(update(Reply).values(updated_at=utcnow() - SENDING_MAX))
    work(db, outbox)
    work(db, outbox)
    assert shown(client, email) == [("review", None)]
    assert outbox.messages == []
    assert len(notices(db)) == 1 and "may or may not" in notices(db)[0]
    assert outcomes(db)[-1] == ("assistant", "unknown")


@pytest.mark.parametrize(
    ("changes", "recipient"),
    [
        ({"reply_to": "other@example.net"}, "other@example.net"),
        ({"reply_to": "a@example.com, b@example.com"}, None),
        ({"from_address": "\u0430na@example.com"}, None),  # a Cyrillic letter
        ({"from_address": ""}, None),
        ({"from_address": "ana@localhost"}, None),
    ],
)
def test_the_recipient_is_one_plain_address(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    changes: dict[str, str],
    recipient: str | None,
) -> None:
    res = client.get(url(drafted(db, user, mailbox, **changes)))
    if recipient:
        assert res.json()["recipient"] == recipient
    else:
        assert res.json()["error"]["code"] == "bad_recipient"


def test_a_subject_is_answered_once(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox
) -> None:
    for uid, (subject, expected) in enumerate((("RE: x", "RE: x"), ("", "Re:"))):
        email = drafted(db, user, mailbox, subject=subject, uid=uid + 1)
        assert client.get(url(email)).json()["subject"] == expected


def test_only_the_mailbox_in_use_can_send(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    approve(client, csrf, email)
    # The mail process now has another mailbox, or another owner.
    work(db, outbox, mail_username="new@mail.test")
    other = create_user(
        db, email="other@example.com", password=ACCOUNT_PASSWORD, display_name="Other"
    )
    work(db, outbox, mail_user_email=other.email)
    assert outbox.messages == [] and shown(client, email) == [("approved", None)]

    off = drafted(db, user, mailbox, uid=2)
    mailbox.send_from = None
    db.commit()
    assert client.get(url(off)).json()["error"]["code"] == "sending_off"
    assert client.get(f"/api/v1/mail/emails/{off.id}").json()["can_send"] is False


def test_someone_elses_email_cannot_be_answered(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    other = create_user(
        db, email="other@example.com", password=ACCOUNT_PASSWORD, display_name="Other"
    )
    theirs = add_mailbox(db, other, ACCOUNT)
    theirs.send_from = USERNAME
    email = drafted(db, other, theirs)
    assert client.get(url(email)).status_code == 404
    assert approve(client, csrf, email, "0" * 64).status_code == 404


def test_the_text_is_erased_after_30_days(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    approve(client, csrf, email)
    work(db, outbox)
    db.execute(update(Reply).values(created_at=utcnow() - service.TEXT_KEPT - timedelta(seconds=1)))
    service.erase_old_content(db)
    db.commit()
    (reply,) = client.get(f"/api/v1/mail/emails/{email.id}").json()["replies"]
    assert (reply["text"], reply["recipient"]) == (None, "ana@example.com")


def test_the_activity_page_names_the_email(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox, subject="Lunch")
    approve(client, csrf, email)
    work(db, outbox)
    items = client.get("/api/v1/ai/activity").json()["items"]
    assert [(i["action"], i["outcome"], i["label"]) for i in items] == [
        ("send_email", "executed", "Lunch"),
        ("send_email", "approved", "Lunch"),
    ]


def test_a_broken_queue_waits_before_it_is_tried_again(
    db: Session, user: User, outbox: FakeOutbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("private words")

    monkeypatch.setattr(service, "get_owner", broken)
    assert work(db, outbox) == mail_worker.SEND_ERROR_SECONDS
