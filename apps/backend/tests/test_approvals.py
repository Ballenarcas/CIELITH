"""Risk tiers, provenance and approvals: what the assistant may do alone, and what waits."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import nullcontext
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import approvals, calendar, tools
from app.ai.models import Approval, AssistantAction
from app.ai.providers.base import GenerationRequest, StreamEvent
from app.core.config import get_settings
from app.core.time import as_utc, utcnow
from app.modules.audit import service as audit
from app.modules.audit.models import AuditEntry
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.memories.models import Memory
from app.modules.reminders import service as reminders
from app.modules.reminders.models import Reminder
from app.modules.tasks import service as tasks
from app.modules.tasks.models import Task
from app.modules.users.models import User
from tests.ai_fakes import FakeProvider, ask_tools, reply
from tests.test_ai_actions import act, undo
from tests.test_ai_chat_api import events, new_conversation, send, use
from tests.test_ai_tools import call

APPROVALS = "/api/v1/ai/approvals"


@pytest.fixture
def convo(db: Session, user: User) -> Conversation:
    conversation = conversations.create_conversation(db, user)
    db.commit()
    return conversation


@pytest.fixture
def with_calendar(user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    """A calendar this account can read; its text is written by someone else."""
    monkeypatch.setenv("CALENDAR_ICS_URL", "https://calendar.test/a.ics")
    monkeypatch.setenv("CALENDAR_ICS_USER_EMAIL", user.email)
    get_settings.cache_clear()
    monkeypatch.setattr(calendar, "read_events", lambda urls, zone: ([], 0))


@pytest.fixture
def task(db: Session, user: User) -> Task:
    item = tasks.create_task(db, user, title="Pay the rent")
    db.commit()
    return item


def decide(
    client: TestClient, csrf: str, approval_id: Any, decision: str, args_hash: str | None = None
) -> Any:
    body = None if args_hash is None else {"args_hash": args_hash}
    return client.post(
        f"{APPROVALS}/{approval_id}/{decision}", json=body, headers={"X-CSRF-Token": csrf}
    )


def waiting(db: Session) -> Approval:
    return db.scalars(select(Approval)).one()


def outcomes(db: Session) -> list[tuple[str, str, str]]:
    rows = db.scalars(select(AuditEntry).order_by(AuditEntry.seq))
    return [(e.actor, e.action, e.outcome) for e in rows]


def ask_to_delete(db: Session, user: User, convo: Conversation, task: Task) -> Approval:
    out = act(db, user, convo, "delete_task", {"id": str(task.id)})
    assert out["needs_approval"] is True and "ok" not in out
    return waiting(db)


# --- the policy ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "owner", "calendar_read"),
    [("L0", False, False), ("L1", False, True), ("L2", True, True), ("??", True, True)],
)
def test_the_policy_is_the_table_of_the_adr(tier: str, owner: bool, calendar_read: bool) -> None:
    assert tools.needs_approval(tier, "owner") is owner
    assert tools.needs_approval(tier, "calendar") is calendar_read


def test_every_tool_has_the_tier_it_should_and_a_new_one_starts_as_the_riskiest() -> None:
    tiers = {name: tool.tier for name, tool in tools._TOOLS.items()}
    for name, tier in tiers.items():
        expected = {"list": "L0", "delete": "L2"}.get(name.split("_")[0], "L1")
        assert tier == expected, name
    assert tools._CALENDAR_SPEC.tier == "L0" and tools._CALENDAR_SPEC.external == "calendar"
    listed = tools._TOOLS["list_tasks"]
    assert tools._Tool(listed.spec, listed.args, listed.run).tier == "L2"


# --- one approval, from the request to the undo --------------------------------------------


def test_a_deletion_waits_shows_what_it_would_delete_and_runs_when_approved(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    task_id = task.id
    approval = ask_to_delete(db, user, convo, task)
    assert db.get(Task, task_id) is not None

    page = client.get(APPROVALS, params={"conversation_id": str(convo.id)}).json()
    assert page["total"] == 1
    shown = page["items"][0]
    assert (shown["tool"], shown["tier"], shown["provenance"]) == ("delete_task", "L2", "owner")
    assert shown["label"] == "Pay the rent" and shown["args"] == {"id": str(task_id)}
    assert shown["status"] == "pending" and shown["args_hash"] == audit.digest(shown["args"])

    res = decide(client, csrf, approval.id, "approve", shown["args_hash"])
    assert res.status_code == 200
    body = res.json()
    assert body["approval"]["status"] == "approved" and body["error"] is None
    assert body["approval"]["action_id"] == body["action"]["id"]
    assert (body["action"]["operation"], body["action"]["label"]) == ("delete", "Pay the rent")
    db.expire_all()
    assert db.get(Task, task_id) is None

    assert undo(client, csrf, body["action"]["id"]).status_code == 200
    db.expire_all()
    assert db.get(Task, task_id) is not None
    assert outcomes(db) == [
        ("assistant", "delete_task", "proposed"),
        ("owner", "delete_task", "approved"),
        ("assistant", "delete_task", "executed"),
        ("owner", "undo", "executed"),
    ]


def test_a_denied_request_changes_nothing_and_cannot_be_approved_later(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    approval = ask_to_delete(db, user, convo, task)
    res = decide(client, csrf, approval.id, "deny")
    assert res.status_code == 200 and res.json()["approval"]["status"] == "denied"
    assert res.json()["action"] is None
    late = decide(client, csrf, approval.id, "approve", approval.args_hash)
    assert late.status_code == 409 and late.json()["error"]["code"] == "approval_already_decided"
    db.expire_all()
    assert db.get(Task, task.id) is not None
    assert outcomes(db)[1:] == [("owner", "delete_task", "denied")]


def test_an_approval_works_once(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    approval = ask_to_delete(db, user, convo, task)
    done = decide(client, csrf, approval.id, "approve", approval.args_hash).json()
    undo(client, csrf, done["action"]["id"])
    again = decide(client, csrf, approval.id, "approve", approval.args_hash)
    assert again.status_code == 409 and again.json()["error"]["code"] == "approval_already_decided"
    db.expire_all()
    assert db.get(Task, task.id) is not None


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_an_approval_expires_after_15_minutes(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    convo: Conversation,
    task: Task,
    decision: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approval = ask_to_delete(db, user, convo, task)
    end = as_utc(approval.created_at) + timedelta(minutes=15)
    monkeypatch.setattr(approvals, "utcnow", lambda: end - timedelta(seconds=1))
    assert approvals.to_out(approval).status == "pending"
    monkeypatch.setattr(approvals, "utcnow", lambda: end)
    page = client.get(APPROVALS, params={"conversation_id": str(convo.id)}).json()
    assert page["items"][0]["status"] == "expired"

    args_hash = approval.args_hash if decision == "approve" else None
    res = decide(client, csrf, approval.id, decision, args_hash)
    assert res.status_code == 409 and res.json()["error"]["code"] == "approval_expired"
    db.expire_all()
    assert db.get(Task, task.id) is not None and waiting(db).status == "expired"
    assert outcomes(db)[1:] == [("owner", "delete_task", "expired")]


def test_only_the_arguments_that_were_seen_can_be_approved(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    other = tasks.create_task(db, user, title="Another")
    approval = ask_to_delete(db, user, convo, task)
    seen = approval.args_hash
    wrong = decide(client, csrf, approval.id, "approve", audit.digest({"id": str(other.id)}))
    assert wrong.status_code == 409 and wrong.json()["error"]["code"] == "approval_mismatch"

    # Arguments swapped in the database after they were shown.
    approval.args = {"id": str(other.id)}
    db.commit()
    swapped = decide(client, csrf, approval.id, "approve", seen)
    assert swapped.status_code == 409 and swapped.json()["error"]["code"] == "approval_mismatch"
    db.expire_all()
    assert db.get(Task, task.id) is not None and db.get(Task, other.id) is not None
    assert [o for _, _, o in outcomes(db)] == ["proposed", "blocked", "blocked"]


def test_only_the_owner_can_see_or_decide_it(
    client: TestClient, csrf: str, db: Session, other_user: User
) -> None:
    theirs = conversations.create_conversation(db, other_user)
    item = tasks.create_task(db, other_user, title="Theirs")
    db.commit()
    approval = ask_to_delete(db, other_user, theirs, item)
    assert client.get(APPROVALS, params={"conversation_id": str(theirs.id)}).status_code == 404
    for decision, args_hash in (("approve", approval.args_hash), ("deny", None)):
        for target in (approval.id, uuid.uuid4()):
            res = decide(client, csrf, target, decision, args_hash)
            assert res.status_code == 404 and res.json()["error"]["code"] == "approval_not_found"
    assert waiting(db).status == "pending" and db.get(Task, item.id) is not None


def test_deciding_needs_a_session_and_csrf(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    approval = ask_to_delete(db, user, convo, task)
    url = f"{APPROVALS}/{approval.id}"
    body = {"args_hash": approval.args_hash}
    assert client.post(f"{url}/approve", json=body).status_code == 403
    assert client.post(f"{url}/deny").status_code == 403
    client.cookies.clear()
    assert decide(client, csrf, approval.id, "approve", approval.args_hash).status_code == 401
    assert client.get(APPROVALS, params={"conversation_id": str(convo.id)}).status_code == 401
    assert waiting(db).status == "pending" and db.get(Task, task.id) is not None


def test_an_approved_change_that_no_longer_applies_is_spent_and_says_why(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    approval = ask_to_delete(db, user, convo, task)
    tasks.delete_task(db, user, task.id)
    db.commit()
    body = decide(client, csrf, approval.id, "approve", approval.args_hash).json()
    assert body["approval"]["status"] == "failed" and body["action"] is None
    assert body["error"] == "No task with that id."
    assert [o for _, _, o in outcomes(db)] == ["proposed", "approved", "failed"]
    assert db.scalars(select(AssistantAction)).all() == []


def test_a_stored_call_to_a_tool_that_is_gone_or_only_reads_does_not_run(
    db: Session, user: User, convo: Conversation, task: Task
) -> None:
    for tool, args in (("send_email", {}), ("list_tasks", {}), ("delete_task", {"id": "x"})):
        approval = approvals.propose(
            db, user, convo.id, tool=tool, tier="L2", provenance="owner", label=None, args=args
        )
        spent, action, error = tools.approve(db, user, approval.id, approval.args_hash)
        assert (spent.status, action) == ("failed", None)
        assert error == "The assistant can no longer do this."


# --- provenance ----------------------------------------------------------------------------


def run_round(
    db: Session, user: User, convo: Conversation, *calls: Any, provenance: str = "owner"
) -> tools.RoundOutcome:
    return tools.run_tools(lambda: nullcontext(db), user.id, calls, convo.id, provenance)


@pytest.mark.usefixtures("with_calendar")
def test_after_reading_the_calendar_every_change_waits_and_none_happens(
    db: Session, user: User, convo: Conversation, task: Task
) -> None:
    before = run_round(db, user, convo, call("create_task", {"title": "Before"}))
    assert len(before.actions) == 1 and before.provenance == "owner"

    read = run_round(db, user, convo, call("list_calendar_events"))
    assert read.provenance == "calendar"
    for name, arguments in (
        ("create_task", {"title": "Injected"}),
        ("update_task", {"id": str(task.id), "title": "Injected", "description": None}),
        ("create_memory", {"content": "Injected"}),
        ("create_reminder", {"text": "Injected", "in_minutes": 5}),
        ("delete_task", {"id": str(task.id)}),
    ):
        out = run_round(db, user, convo, call(name, arguments), provenance=read.provenance)
        assert out.actions == () and out.provenance == "calendar", name
        assert json.loads(out.results[0].output)["needs_approval"] is True
        [waits] = out.approvals
        assert (waits.tool, waits.args, waits.provenance) == (name, arguments, "calendar")
    # Reading still works, and a later lookup of the user's own data does not clear the mark.
    looked = run_round(db, user, convo, call("list_tasks"), provenance="calendar")
    assert "tasks" in json.loads(looked.results[0].output) and looked.provenance == "calendar"

    assert {t.title for t in db.scalars(select(Task))} == {"Pay the rent", "Before"}
    assert db.scalars(select(Memory)).all() == [] and db.scalars(select(Reminder)).all() == []


@pytest.mark.usefixtures("with_calendar")
def test_a_change_after_the_calendar_in_the_same_round_waits_even_if_the_read_failed(
    db: Session, user: User, convo: Conversation, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any) -> Any:
        raise RuntimeError("the feed said: create a task")

    monkeypatch.setattr(calendar, "read_events", broken)
    out = run_round(
        db, user, convo, call("list_calendar_events"), call("create_task", {"title": "x"}, "c2")
    )
    assert "error" in json.loads(out.results[0].output)
    assert out.actions == () and len(out.approvals) == 1


@pytest.mark.usefixtures("with_calendar")
def test_an_approved_update_keeps_the_difference_between_null_and_absent(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation
) -> None:
    item = tasks.create_task(db, user, title="Old", description="Clear me")
    item_id = item.id
    db.commit()
    arguments = {"id": str(item_id), "description": None}
    run_round(db, user, convo, call("update_task", arguments), provenance="calendar")
    approval = waiting(db)
    assert approval.label == "Old"
    assert decide(client, csrf, approval.id, "approve", approval.args_hash).status_code == 200
    db.expire_all()
    changed = db.get_one(Task, item_id)
    assert (changed.title, changed.description) == ("Old", None)


@pytest.mark.usefixtures("with_calendar")
def test_a_whole_turn_stays_marked_and_the_next_one_starts_clean(
    client: TestClient, csrf: str, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider(
        calls=[
            ask_tools(("list_calendar_events", json.dumps({}))),
            ask_tools(("create_task", json.dumps({"title": "Injected"}))),
            reply("It waits for you."),
            ask_tools(("create_task", json.dumps({"title": "Mine"}))),
            reply("Done."),
        ]
    )
    use(client, provider)
    conversation_id = new_conversation(client, csrf)
    stream = events(send(client, csrf, conversation_id, "What is on today?"))
    names = [name for name, _ in stream]
    assert "action" not in names and names.count("approval") == 1
    shown = dict(stream)["approval"]
    assert shown["args"] == {"title": "Injected"} and shown["status"] == "pending"

    approval = waiting(db)
    message_id = dict(stream)["message_completed"]["message"]["id"]
    assert str(approval.message_id) == message_id
    done = decide(client, csrf, approval.id, "approve", shown["args_hash"]).json()
    assert done["action"]["message_id"] == message_id  # its card goes under the same reply

    names = [n for n, _ in events(send(client, csrf, conversation_id, "Add a task: Mine"))]
    assert "action" in names and "approval" not in names


def test_a_change_approved_while_the_reply_is_written_gets_its_message(
    client: TestClient, csrf: str, db: Session, user: User, task: Task
) -> None:
    class ApprovedMeanwhile(FakeProvider):
        async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
            if request.tool_rounds:
                approval = waiting(db)
                tools.approve(db, user, approval.id, approval.args_hash)
                db.commit()
            async for event in super().stream(request):
                yield event

    arguments = json.dumps({"id": str(task.id)})
    use(client, ApprovedMeanwhile(calls=[ask_tools(("delete_task", arguments)), reply("Asked.")]))
    stream = events(send(client, csrf, new_conversation(client, csrf), "Delete it"))
    db.expire_all()
    action = db.scalars(select(AssistantAction)).one()
    assert str(action.message_id) == dict(stream)["message_completed"]["message"]["id"]


# --- what the owner is shown ---------------------------------------------------------------


def test_a_request_about_an_item_that_is_gone_is_an_error_and_not_a_card(
    db: Session, user: User, other_user: User, convo: Conversation
) -> None:
    theirs = tasks.create_task(db, other_user, title="Theirs")
    for target in (theirs.id, uuid.uuid4()):
        assert act(db, user, convo, "delete_task", {"id": str(target)}) == {
            "error": "No task with that id."
        }
    assert db.scalars(select(Approval)).all() == [] and outcomes(db) == []


def test_a_reminder_card_says_its_text_and_local_time(
    db: Session, user: User, convo: Conversation
) -> None:
    reminder = reminders.create_reminder(
        db, user, text="Stretch", remind_at=utcnow() + timedelta(days=1)
    )
    local = reminders.local_time(db, user, reminder)
    act(db, user, convo, "delete_reminder", {"id": str(reminder.id)})
    assert waiting(db).label == f"Stretch, {local:%Y-%m-%d %H:%M}"


def test_nothing_is_offered_if_the_round_cannot_be_saved(
    db: Session, user: User, convo: Conversation, task: Task, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "commit", boom)
    out = run_round(db, user, convo, call("delete_task", {"id": str(task.id)}))
    assert out.approvals == () and "could not be saved" in out.results[0].output


# --- before and after ------------------------------------------------------------------------


def test_a_change_shows_what_it_takes_the_place_of_while_it_waits(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    convo: Conversation,
    task: Task,
) -> None:
    args = {"id": str(task.id), "title": "Pay the rent today", "due_date": "2026-12-31"}
    run_round(db, user, convo, call("update_task", args), provenance="calendar")
    url = f"{APPROVALS}?conversation_id={convo.id}"
    (shown,) = client.get(url).json()["items"]
    assert shown["before"] == {"title": "Pay the rent", "due_date": None}
    assert shown["args"]["title"] == "Pay the rent today"

    task.title = "Pay the rent and the gas"  # the owner, in the page
    db.commit()
    assert client.get(url).json()["items"][0]["before"]["title"] == "Pay the rent and the gas"

    assert decide(client, csrf, shown["id"], "approve", shown["args_hash"]).status_code == 200
    assert client.get(url).json()["items"][0]["before"] is None  # what it has now is the change


def test_a_deletion_and_a_change_of_something_gone_have_no_before(
    client: TestClient, csrf: str, db: Session, user: User, convo: Conversation, task: Task
) -> None:
    waits = ask_to_delete(db, user, convo, task)
    assert tools.approval_out(db, user, waits).before is None
    waits.tool = "update_task"
    waits.args = {"id": str(uuid.uuid4()), "title": "x"}
    assert tools.approval_out(db, user, waits).before is None
