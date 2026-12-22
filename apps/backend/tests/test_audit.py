"""The audit log: every write of the assistant and every undo, in a chain that shows tampering."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import cli
from app.modules.audit import service as audit
from app.modules.audit.models import AuditEntry
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.users.models import User
from tests.test_ai_actions import act, act_approved, undo
from tests.test_cli import _use_test_db  # noqa: F401  (autouse here too)


@pytest.fixture
def convo(db: Session, user: User) -> Conversation:
    conversation = conversations.create_conversation(db, user)
    db.commit()
    return conversation


def entries(db: Session) -> list[AuditEntry]:
    return list(db.scalars(select(AuditEntry).order_by(AuditEntry.seq)))


def test_each_write_and_undo_is_logged_with_its_tier_and_a_hash_of_its_arguments(
    db: Session, user: User, convo: Conversation, client: TestClient, csrf: str
) -> None:
    arguments = {"title": "Call the bank", "description": "About the card"}
    created = act(db, user, convo, "create_task", arguments)
    deleted = act_approved(db, user, convo, "delete_task", {"id": created["task"]["id"]})
    act(db, user, convo, "create_reminder", {"text": "Stretch", "in_minutes": 5})
    assert undo(client, csrf, deleted["action_id"]).status_code == 200
    assert undo(client, csrf, deleted["action_id"]).status_code == 409  # refused: not logged

    rows = entries(db)
    assert [(e.actor, e.action, e.tier, e.outcome) for e in rows] == [
        ("assistant", "create_task", "L1", "executed"),
        ("assistant", "delete_task", "L2", "proposed"),
        ("owner", "delete_task", "L2", "approved"),
        ("assistant", "delete_task", "L2", "executed"),
        ("assistant", "create_reminder", "L1", "executed"),
        ("owner", "undo", None, "executed"),
    ]
    first = rows[0]
    assert first.user_id == user.id and first.provenance == "owner"
    assert (first.entity, str(first.entity_id)) == ("task", created["task"]["id"])
    assert first.args_hash == audit.digest(arguments)
    # One hash and one approval tie the three entries of a deletion together.
    assert len({(e.args_hash, e.approval_id) for e in rows[1:4]}) == 1
    assert rows[1].approval_id is not None and first.approval_id is None
    stored = json.dumps(
        [[getattr(e, c.key) for c in AuditEntry.__table__.c] for e in rows], default=str
    )
    assert "Call the bank" not in stored and "Stretch" not in stored
    assert audit.verify(db) == (6, None, rows[-1].hash)


def test_a_failed_call_or_a_lookup_leaves_no_entry(
    db: Session, user: User, convo: Conversation
) -> None:
    act(db, user, convo, "delete_task", {"id": "00000000-0000-0000-0000-000000000000"})
    act(db, user, convo, "list_tasks", {})
    assert entries(db) == []
    assert audit.verify(db) == (0, None, audit.GENESIS)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda db, rows: db.execute(
            update(AuditEntry).where(AuditEntry.seq == rows[1].seq).values(outcome="denied")
        ),
        lambda db, rows: db.execute(delete(AuditEntry).where(AuditEntry.seq == rows[1].seq)),
        # Rewriting an entry and its own hash still breaks the link to the next one.
        lambda db, rows: db.execute(
            update(AuditEntry).where(AuditEntry.seq == rows[1].seq).values(hash="f" * 64, tier="L0")
        ),
    ],
    ids=["changed", "removed", "rehashed"],
)
def test_tampering_breaks_the_chain_and_the_command_says_where(
    tamper: Any,
    request: pytest.FixtureRequest,
    db: Session,
    user: User,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for number in range(3):
        audit.record(db, user.id, actor="owner", action=f"a{number}", outcome="executed")
    db.commit()
    assert cli.main(["verify-audit"]) == 0
    assert "intact: 3 entries" in capsys.readouterr().out

    rows = entries(db)
    tamper(db, rows)
    db.commit()
    db.expire_all()
    assert cli.main(["verify-audit"]) == 1
    # A changed or rehashed entry is the broken one; a removed one breaks the next.
    removed = request.node.callspec.id == "removed"
    first_bad = rows[2 if removed else 1].seq
    assert audit.verify(db)[:2] == (1, first_bad)
    assert f"broken at entry {first_bad}" in capsys.readouterr().err
