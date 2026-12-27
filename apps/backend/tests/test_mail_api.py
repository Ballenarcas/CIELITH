"""What the owner and the assistant can see of the stored email."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import tools
from app.ai.context import system_prompt
from app.ai.providers.base import ToolCall
from app.core.time import utcnow
from app.modules.mail.models import CATEGORIES, Email, Mailbox
from app.modules.mail.schemas import EmailOut
from app.modules.users.models import User
from app.modules.users.service import get_settings_for
from tests.ai_fakes import FakeProvider, ask_tools, reply
from tests.test_ai_chat_api import new_conversation, send, use

URL = "/api/v1/mail"
SECRET = "The text of the email"


def add_mailbox(db: Session, user: User, account: str = "me@mail.example.com") -> Mailbox:
    row = db.scalar(select(Mailbox).where(Mailbox.user_id == user.id, Mailbox.account == account))
    if row is None:
        row = Mailbox(user_id=user.id, account=account)
        db.add(row)
        db.commit()
    return row


def add_email(db: Session, user: User, uid: int = 1, **changes: Any) -> Email:
    values: dict[str, Any] = {
        "received_at": datetime(2026, 12, 1, 9, 30, tzinfo=UTC) + timedelta(minutes=uid),
        "from_name": "Ana",
        "from_address": "ana@example.com",
        "subject": f"Subject {uid}",
        "message_id": "",
        "reference_ids": "",
        "text": SECRET,
        "truncated": False,
        "attachments": [],
        "bulk": False,
    }
    if "mailbox_id" not in changes:
        values["mailbox_id"] = add_mailbox(db, user).id
    email = Email(user_id=user.id, uid_validity=1, uid=uid, **values | changes)
    db.add(email)
    db.commit()
    return email


def subjects(client: TestClient, query: str = "") -> list[str]:
    res = client.get(f"{URL}/emails{query}")
    assert res.status_code == 200, res.text
    return [item["subject"] for item in res.json()["items"]]


def ask(db: Session, user: User, **arguments: Any) -> dict[str, Any]:
    call = ToolCall("c1", "list_emails", json.dumps(arguments))
    out: dict[str, Any] = json.loads(tools.run_tool(db, user, call))
    return out


# --- the page --------------------------------------------------------------------------------


def test_needs_a_session(client: TestClient, db: Session, user: User) -> None:
    email = add_email(db, user)
    for path in ("status", "emails", f"emails/{email.id}"):
        assert client.get(f"{URL}/{path}").status_code == 401


def test_the_list_has_no_text_and_the_email_has(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    email = add_email(
        db, user, category="reply", urgent=True, summary="Asks for a date.", attachments=["a.pdf"]
    )
    email.reply_to = "eve@example.com"
    db.commit()
    (item,) = client.get(f"{URL}/emails").json()["items"]
    assert item == {
        "id": str(email.id),
        "received_at": "2026-12-01T09:31:00Z",
        "from_name": "Ana",
        "from_address": "ana@example.com",
        "subject": "Subject 1",
        "bulk": False,
        "category": "reply",
        "urgent": True,
        "summary": "Asks for a date.",
    }
    assert client.get(f"{URL}/emails/{email.id}").json() == item | {
        "reply_to": "eve@example.com",
        "text": SECRET,
        "truncated": False,
        "attachments": ["a.pdf"],
        "draft": None,
        "files": [],
        "can_send": False,
        "replies": [],
    }


def test_filters_searches_and_pages(client: TestClient, csrf: str, db: Session, user: User) -> None:
    add_email(db, user, 1, subject="Lunch", category="reply")
    add_email(db, user, 2, subject="News 100%", bulk=True)
    add_email(db, user, 3, subject="Fyi", category="info", from_name="", from_address="bob@x.org")
    assert subjects(client) == ["Fyi", "News 100%", "Lunch"]
    assert subjects(client, "?category=reply") == ["Lunch"]
    assert subjects(client, "?bulk=false") == ["Fyi", "Lunch"]
    assert subjects(client, "?q=BOB@") == ["Fyi"]
    assert subjects(client, "?q=ana&bulk=false") == ["Lunch"]
    assert subjects(client, "?q=%25") == ["News 100%"]  # a percent sign is not a wildcard
    assert subjects(client, "?q=text%20of") == []  # the text is not searched
    assert subjects(client, "?limit=1&offset=1") == ["News 100%"]
    assert client.get(f"{URL}/emails?category=spam").status_code == 422


def test_someone_elses_email_does_not_exist(
    client: TestClient, csrf: str, db: Session, other_user: User
) -> None:
    theirs = add_email(db, other_user)
    assert subjects(client) == []
    assert client.get(f"{URL}/status").json()["set_up"] is False
    for email_id in (theirs.id, uuid.uuid4()):
        res = client.get(f"{URL}/emails/{email_id}")
        assert (res.status_code, res.json()["error"]["code"]) == (404, "not_found")


def test_the_status_is_that_of_the_mailbox_in_use(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    never = {"stopped": False, "importing": False, "import_count": None, "import_capped": False}
    empty = {"set_up": False, "checked_at": None, "last_error": None, "sorting_error": None}
    assert client.get(f"{URL}/status").json() == empty | never
    old = add_mailbox(db, user, "old@mail.example.com")
    old.checked_at = utcnow() - timedelta(days=9)
    old.last_error = "connection"
    add_mailbox(db, user).last_error = "auth"
    db.commit()
    expected = empty | {"set_up": True, "last_error": "auth"}
    assert client.get(f"{URL}/status").json() == expected | never


def test_the_status_says_when_nothing_reads_the_inbox(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    mailbox = add_mailbox(db, user)

    def stopped(minutes: int, error: str | None = None) -> bool:
        mailbox.checked_at = utcnow() - timedelta(minutes=minutes)
        mailbox.last_error = error
        db.commit()
        return bool(client.get(f"{URL}/status").json()["stopped"])

    assert not stopped(14)
    assert stopped(16)
    assert not stopped(16, "auth")  # it runs, and says what is wrong
    # It never finished the first check.
    mailbox.checked_at, mailbox.last_error = None, None
    mailbox.created_at = utcnow() - timedelta(minutes=16)
    db.commit()
    assert client.get(f"{URL}/status").json()["stopped"] is True


def test_every_stored_category_can_be_shown() -> None:
    allowed = EmailOut.model_json_schema()["properties"]["category"]["anyOf"][0]["enum"]
    assert tuple(allowed) == CATEGORIES


# --- the assistant ---------------------------------------------------------------------------


def test_the_tool_exists_only_for_the_account_with_a_mailbox(
    db: Session, user: User, other_user: User
) -> None:
    assert ask(db, user)["error"].startswith("Unknown tool.")
    add_mailbox(db, user)
    assert ask(db, user) == {"total": 0, "shown": 0, "emails": []}
    assert ask(db, other_user)["error"].startswith("Unknown tool.")
    spec = tools.tool_specs(email=True)[-1]
    assert spec.name == "list_emails" and "Read-only." in spec.description
    assert set(spec.parameters["properties"]) == set(tools.ListEmailsArgs.model_fields)
    assert "list_emails" in system_prompt("Ada", email=True)
    assert "list_emails" not in system_prompt("Ada", calendar=True)


def test_the_assistant_never_gets_the_text_nor_the_names_of_files(db: Session, user: User) -> None:
    get_settings_for(db, user.id).timezone = "Europe/Madrid"
    add_email(db, user, attachments=["plan.pdf"], category="info", summary="S", subject="x" * 999)
    out = ask(db, user)
    assert out["emails"] == [
        {
            "received": "2026-12-01T10:31",
            "from_name": "Ana",
            "from_address": "ana@example.com",
            "subject": "x" * 300 + "…",
            "category": "info",
            "urgent": False,
            "summary": "S",
        }
    ]


def test_the_tool_leaves_out_bulk_mail_unless_asked(db: Session, user: User) -> None:
    add_email(db, user, 1, category="reply")
    add_email(db, user, 2, bulk=True)
    add_email(db, user, 3)
    kinds = [e["category"] for e in ask(db, user)["emails"]]
    assert kinds == ["unsorted", "reply"]
    assert [e["category"] for e in ask(db, user, include_bulk=True)["emails"]][1] == "bulk"
    assert ask(db, user, category="reply")["total"] == 1
    assert "error" in ask(db, user, category="bulk")


def test_a_whole_turn_offers_the_tool_and_sends_no_text(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    add_email(db, user)
    provider = FakeProvider(calls=[ask_tools(("list_emails", "{}")), reply("One email.")])
    use(client, provider)
    assert send(client, csrf, new_conversation(client, csrf), "Any email?").status_code == 200
    first, second = provider.requests
    assert "list_emails" in [t.name for t in first.tools] and "list_emails" in first.system
    assert "Subject 1" in second.tool_rounds[0].results[0].output
    assert SECRET not in repr(provider.requests)


@pytest.mark.parametrize(
    ("read", "expected"),
    [
        (["email"], "email"),
        (["calendar", "email"], "calendar+email"),
        (["email", "calendar", "email"], "calendar+email"),
    ],
)
def test_a_turn_remembers_everything_it_read(read: list[str], expected: str) -> None:
    done = tools.Round()
    for external in read:
        done.has_read(external)
    assert done.provenance == expected
    assert tools.needs_approval("L1", done.provenance)
