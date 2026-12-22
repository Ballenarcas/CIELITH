"""The activity page: the owner's audit entries with the names of what they are about."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.ai import approvals
from app.ai.models import Approval, AssistantAction
from app.modules.audit import service as audit
from app.modules.audit.models import AuditEntry
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.users.models import User
from app.modules.users.service import create_user
from tests.conftest import PASSWORD
from tests.test_ai_actions import act, act_approved, undo

ACTIVITY = "/api/v1/ai/activity"


@pytest.fixture
def convo(db: Session, user: User) -> Conversation:
    conversation = conversations.create_conversation(db, user)
    db.commit()
    return conversation


def rows(client: TestClient, **params: int) -> list[dict[str, Any]]:
    res = client.get(ACTIVITY, params=params)
    assert res.status_code == 200, res.text
    items: list[dict[str, Any]] = res.json()["items"]
    return items


def test_shows_what_was_done_and_decided_with_names_newest_first(
    db: Session,
    user: User,
    convo: Conversation,
    client: TestClient,
    csrf: str,
) -> None:
    created = act(db, user, convo, "create_task", {"title": "Call the bank"})
    task_id = created["task"]["id"]
    act(db, user, convo, "update_task", {"id": task_id, "title": "Call the new bank"})
    deleted = act_approved(db, user, convo, "delete_task", {"id": task_id})
    assert undo(client, csrf, deleted["action_id"]).status_code == 200
    act(db, user, convo, "create_memory", {"content": "x" * 200})

    items = rows(client)
    assert [(i["actor"], i["action"], i["outcome"]) for i in items] == [
        ("assistant", "create_memory", "executed"),
        ("owner", "undo", "executed"),
        ("assistant", "delete_task", "executed"),
        ("owner", "delete_task", "approved"),
        ("assistant", "delete_task", "proposed"),
        ("assistant", "update_task", "executed"),
        ("assistant", "create_task", "executed"),
    ]
    assert items[0]["label"] == "x" * 80 + "…"
    assert {i["label"] for i in items[1:]} == {"Call the new bank"}
    assert "hash" not in items[0] and "args_hash" not in items[0]

    page = client.get(ACTIVITY, params={"limit": 2, "offset": 2}).json()
    assert page["total"] == 7 and page["items"] == items[2:4]


def test_a_rejected_creation_is_named_and_marked(
    db: Session,
    user: User,
    convo: Conversation,
    client: TestClient,
    csrf: str,
) -> None:
    approvals.propose(
        db,
        user,
        convo.id,
        tool="create_task",
        tier="L1",
        provenance="calendar",
        label=None,
        args={"title": "Pay Eve"},
    )
    db.commit()
    approvals.deny(db, user, db.scalars(select(Approval.id)).one())
    db.commit()
    assert [(i["outcome"], i["label"], i["provenance"]) for i in rows(client)] == [
        ("denied", "Pay Eve", "calendar"),
        ("proposed", "Pay Eve", "calendar"),
    ]


def test_entries_outlive_the_conversation_without_their_names(
    db: Session,
    user: User,
    convo: Conversation,
    client: TestClient,
    csrf: str,
) -> None:
    created = act(db, user, convo, "create_task", {"title": "Call the bank"})
    act_approved(db, user, convo, "delete_task", {"id": created["task"]["id"]})
    for model in (Approval, AssistantAction):  # what PostgreSQL does with a conversation
        db.execute(delete(model))
    db.commit()
    items = rows(client)
    assert len(items) == 4 and {i["label"] for i in items} == {None}


def test_only_the_owner_sees_their_entries(
    db: Session, user: User, client: TestClient, csrf: str
) -> None:
    other = create_user(db, email="other@example.com", password=PASSWORD, display_name="O")
    theirs = conversations.create_conversation(db, other)
    db.commit()
    act(db, other, theirs, "create_task", {"title": "Private"})
    assert client.get(ACTIVITY).json()["total"] == 0


def test_the_check_reports_a_changed_entry(
    db: Session,
    user: User,
    convo: Conversation,
    client: TestClient,
    csrf: str,
) -> None:
    assert client.get(f"{ACTIVITY}/check").json() == {"intact": True}
    act(db, user, convo, "create_task", {"title": "Call the bank"})
    assert client.get(f"{ACTIVITY}/check").json() == {"intact": True}
    db.execute(update(AuditEntry).values(outcome="denied"))
    db.commit()
    assert client.get(f"{ACTIVITY}/check").json() == {"intact": False}
    assert audit.verify(db)[1] is not None


def test_it_needs_a_session(client: TestClient) -> None:
    for path in (ACTIVITY, f"{ACTIVITY}/check"):
        assert client.get(path).status_code == 401
