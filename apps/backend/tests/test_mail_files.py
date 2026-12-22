"""Files in a reply: only the owner's, only those approved, and only while they are needed."""

import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.mail import files, service, smtp
from app.modules.mail.models import DraftFile, Email, Mailbox
from app.modules.users.models import User
from app.modules.users.service import create_user
from tests.conftest import PASSWORD
from tests.fake_smtp import FakeOutbox
from tests.test_mail_api import add_mailbox
from tests.test_mail_send import (
    ACCOUNT,
    TEXT,
    approve,
    drafted,
    mailbox,
    notices,
    outbox,
    received,
    shown,
    url,
    work,
)

__all__ = ["mailbox", "outbox"]  # fixtures

PDF = b"%PDF-1.7\r\n.\r\n\x00\xff" * 50


def attach(
    client: TestClient, csrf: str, email: Email, name: str = "plan.pdf", content: bytes = PDF
) -> Any:
    headers = {"X-CSRF-Token": csrf, "X-File-Name": quote(name)}
    return client.post(url(email, "files"), content=content, headers=headers)


def remove(client: TestClient, csrf: str, email: Email, file_id: str) -> Any:
    return client.delete(url(email, f"files/{file_id}"), headers={"X-CSRF-Token": csrf})


def names(client: TestClient, email: Email) -> list[str]:
    detail = client.get(f"/api/v1/mail/emails/{email.id}").json()
    return [file["name"] for file in detail["files"]]


def test_sends_the_approved_files_and_then_deletes_them(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    assert attach(client, csrf, email).status_code == 201
    assert attach(client, csrf, email, "Año 2026 “final”.html", b"<script>").status_code == 201
    other = drafted(db, user, mailbox, uid=2)
    attach(client, csrf, other, "other.txt", b"stays")

    seen = client.get(url(email)).json()
    assert [(f["name"], f["size"]) for f in seen["files"]] == [
        ("plan.pdf", len(PDF)),
        ("Año 2026 “final”.html", 8),
    ]
    assert approve(client, csrf, email, seen["args_hash"]).status_code == 202
    work(db, outbox)

    message = received(outbox.messages[0])
    body = message.get_body()
    assert body is not None and body.get_content().replace("\r\n", "\n").strip() == TEXT
    sent = [
        (p.get_filename(), p.get_content_type(), p.get_content())
        for p in message.iter_attachments()
    ]
    assert sent == [
        ("plan.pdf", "application/pdf", PDF),
        # Not as a page that the recipient's program would show.
        ("Año 2026 “final”.html", "application/octet-stream", b"<script>"),
    ]
    assert [f.name for f in db.scalars(select(DraftFile))] == ["other.txt"]
    (reply,) = client.get(f"/api/v1/mail/emails/{email.id}").json()["replies"]
    assert reply["files"] == seen["files"]


def test_an_approval_does_not_cover_other_files(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    file_id = attach(client, csrf, email).json()["id"]
    seen = client.get(url(email)).json()["args_hash"]
    for name, content in (("plan.pdf", PDF + b"!"), ("other.pdf", PDF)):
        assert remove(client, csrf, email, file_id).status_code == 204
        file_id = attach(client, csrf, email, name, content).json()["id"]
        assert approve(client, csrf, email, seen).json()["error"]["code"] == "reply_changed"
    attach(client, csrf, email, "second.pdf")
    assert approve(client, csrf, email, seen).json()["error"]["code"] == "reply_changed"
    work(db, outbox)
    assert outbox.messages == []


@pytest.mark.parametrize("change", ["changed", "deleted"])
def test_files_that_are_not_those_approved_are_never_sent(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    outbox: FakeOutbox,
    change: str,
) -> None:
    """Even if something other than the API touched them after the approval."""
    email = drafted(db, user, mailbox)
    attach(client, csrf, email)
    assert approve(client, csrf, email).status_code == 202
    if change == "changed":
        db.execute(update(DraftFile).values(content=b"other"))
    else:
        db.execute(
            update(DraftFile).values(created_at=utcnow() - service.TEXT_KEPT - timedelta(seconds=1))
        )
        db.expire_all()
        service.erase_old_content(db)
    work(db, outbox)
    assert outbox.messages == []
    assert shown(client, email) == [("failed", "files")]
    assert len(notices(db)) == 1


def test_files_do_not_change_while_the_reply_is_sent(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox, outbox: FakeOutbox
) -> None:
    email = drafted(db, user, mailbox)
    file_id = attach(client, csrf, email).json()["id"]
    approve(client, csrf, email)
    for res in (attach(client, csrf, email), remove(client, csrf, email, file_id)):
        assert (res.status_code, res.json()["error"]["code"]) == (409, "reply_in_progress")
    outbox.failing = "drop"
    work(db, outbox)
    assert shown(client, email) == [("review", None)]
    assert names(client, email) == ["plan.pdf"]  # kept to send it again


def test_the_limits_count_all_the_files_of_the_reply(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(files, "MAX_BYTES", 10)
    monkeypatch.setattr(files, "MAX_FILES", 3)
    email = drafted(db, user, mailbox)
    for content, status in ((b"x" * 11, 413), (b"x" * 6, 201), (b"x" * 5, 413), (b"x" * 4, 201)):
        assert attach(client, csrf, email, content=content).status_code == status
    assert attach(client, csrf, email, content=b"").status_code == 201
    assert attach(client, csrf, email, content=b"").json()["error"]["code"] == "too_many_files"
    assert len(names(client, email)) == 3


@pytest.mark.parametrize(
    ("name", "stored"),
    [
        ("C:\\Users\\me\\plan.pdf", "plan.pdf"),
        ("../../plan.pdf", "plan.pdf"),
        ("a\r\nBcc: x@example.com.pdf", "a Bcc: x@example.com.pdf"),
        ("invoice\u202efdp.exe", "invoicefdp.exe"),  # it would look like a PDF
        ("x" * 300 + ".pdf", "x" * 146 + ".pdf"),
        ("\u200b", "file"),
    ],
)
def test_a_name_is_plain_and_complete(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    outbox: FakeOutbox,
    name: str,
    stored: str,
) -> None:
    email = drafted(db, user, mailbox)
    assert attach(client, csrf, email, name).json()["name"] == stored
    approve(client, csrf, email)
    work(db, outbox)
    message = received(outbox.messages[0])
    assert [part.get_filename() for part in message.iter_attachments()] == [stored]
    assert message["Bcc"] is None


def test_files_go_with_the_draft_and_after_30_days(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox
) -> None:
    email = drafted(db, user, mailbox)
    attach(client, csrf, email)
    assert client.delete(url(email, "draft"), headers={"X-CSRF-Token": csrf}).status_code == 204
    assert names(client, email) == []
    attach(client, csrf, email, "old.pdf")
    db.execute(
        update(DraftFile).values(created_at=utcnow() - service.TEXT_KEPT - timedelta(seconds=1))
    )
    attach(client, csrf, email, "new.pdf")
    db.expire_all()
    service.erase_old_content(db)
    db.commit()
    assert names(client, email) == ["new.pdf"]


def test_only_the_owner_adds_files_and_only_if_they_can_be_sent(
    client: TestClient, csrf: str, db: Session, user: User, mailbox: Mailbox
) -> None:
    email = drafted(db, user, mailbox)
    assert attach(client, "wrong", email).status_code == 403
    file_id = attach(client, csrf, email).json()["id"]
    assert remove(client, csrf, email, str(uuid.uuid4())).status_code == 404

    other = create_user(db, email="other@example.com", password=PASSWORD, display_name="Other")
    theirs = drafted(db, other, add_mailbox(db, other, ACCOUNT))
    assert attach(client, csrf, theirs).status_code == 404
    assert remove(client, csrf, theirs, file_id).status_code == 404

    mailbox.send_from = None
    db.commit()
    assert attach(client, csrf, email).json()["error"]["code"] == "sending_off"
    assert remove(client, csrf, email, file_id).status_code == 204


def test_a_large_message_has_time_to_leave(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    mailbox: Mailbox,
    outbox: FakeOutbox,
) -> None:
    monkeypatch.setattr(smtp, "TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(smtp, "SLOWEST_BYTES_PER_SECOND", 100)
    outbox.delay = 1.0
    email = drafted(db, user, mailbox)
    attach(client, csrf, email)
    approve(client, csrf, email)
    work(db, outbox)
    assert shown(client, email) == [("sent", None)]
