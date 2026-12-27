"""Run against a real PostgreSQL: RUN_POSTGRES_TESTS=1 plus POSTGRES_* env.

These tests migrate the target database (including a downgrade to base), so only
point them at a disposable database. CI runs them in a service container.
"""

import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from decimal import Decimal
from typing import Any, cast

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, delete, make_url, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from alembic import command
from app.ai import actions, approvals, budget, tools
from app.ai.background import BackgroundModel
from app.ai.errors import ApprovalAlreadyDecidedError, BudgetExceededError
from app.ai.models import AiSettings, Approval, AssistantAction, UsageRecord
from app.ai.pricing import load_catalog
from app.ai.providers.base import ToolCall, Usage
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.api.deps import get_catalog
from app.core.config import get_settings
from app.core.time import utcnow
from app.database.access import APP_ROLE
from app.database.session import get_engine, get_session_opener
from app.modules.audit import service as audit
from app.modules.audit.models import AuditEntry
from app.modules.auth.models import UserSession
from app.modules.auth.service import login
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation
from app.modules.events import queue
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.mail import files, replies
from app.modules.mail import service as mail
from app.modules.mail.errors import FilesTooLargeError, ReplyInProgressError
from app.modules.mail.imap import Fetched
from app.modules.mail.models import Draft, DraftFile, Email, Mailbox, Reply
from app.modules.notifications.service import list_notifications, mark_read
from app.modules.push.models import PushDevice
from app.modules.reminders.service import (
    create_reminder,
    delete_reminder,
    restore_reminder,
    snapshot_reminder,
)
from app.modules.tasks.models import Task
from app.modules.tasks.service import create_task
from app.modules.users.models import User
from app.modules.users.service import (
    UserExistsError,
    count_users,
    create_initial_user,
    update_settings,
)
from app.worker import HANDLERS, run_next
from tests.ai_fakes import FakeProvider, FakeRegistry, reply
from tests.conftest import PASSWORD
from tests.test_worker import write_task

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.environ.get("RUN_POSTGRES_TESTS") != "1", reason="RUN_POSTGRES_TESTS is not set"
    ),
]


@pytest.fixture
def pg() -> Iterator[None]:
    get_engine.cache_clear()
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield
    get_engine().dispose()


def test_concurrent_bootstrap_creates_exactly_one_user(pg: None) -> None:
    n = 8
    barrier = threading.Barrier(n)
    outcomes: list[str] = []

    def attempt(i: int) -> None:
        with Session(get_engine()) as db:
            barrier.wait()
            try:
                create_initial_user(
                    db, email=f"user{i}@example.com", password=PASSWORD, display_name=f"U{i}"
                )
                db.commit()
                outcomes.append("created")
            except UserExistsError:
                outcomes.append("refused")

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert sorted(outcomes) == ["created"] + ["refused"] * (n - 1)
    with Session(get_engine()) as db:
        assert count_users(db) == 1


def test_migration_0002_changes_defaults_without_touching_existing_rows(pg: None) -> None:
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0001")
    with get_engine().begin() as c:
        c.execute(
            text(
                "INSERT INTO users (id, email, password_hash, display_name, created_at, updated_at)"
                " VALUES ('00000000-0000-0000-0000-000000000001', 'old@example.com', 'x', 'Old',"
                " now(), now())"
            )
        )
        c.execute(
            text(
                "INSERT INTO user_settings (user_id, created_at, updated_at)"
                " VALUES ('00000000-0000-0000-0000-000000000001', now(), now())"
            )
        )
    command.upgrade(cfg, "head")
    with get_engine().begin() as c:
        old = c.execute(text("SELECT timezone, locale FROM user_settings")).one()
        assert tuple(old) == ("UTC", "en")  # existing values preserved
        c.execute(
            text(
                "INSERT INTO users (id, email, password_hash, display_name, created_at, updated_at)"
                " VALUES ('00000000-0000-0000-0000-000000000002', 'new@example.com', 'x', 'New',"
                " now(), now())"
            )
        )
        c.execute(
            text(
                "INSERT INTO user_settings (user_id, created_at, updated_at)"
                " VALUES ('00000000-0000-0000-0000-000000000002', now(), now())"
            )
        )
        new = c.execute(
            text(
                "SELECT timezone, locale FROM user_settings WHERE user_id ="
                " '00000000-0000-0000-0000-000000000002'"
            )
        ).one()
        assert tuple(new) == ("Europe/Madrid", "es-ES")


def test_cli_create_user_against_real_session_then_refuses(
    pg: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    monkeypatch.setenv(cli.PASSWORD_ENV, PASSWORD)
    args = ["create-user", "--email", "me@example.com", "--name", "Me"]
    assert cli.main(args) == 0
    assert "Created user me@example.com" in capsys.readouterr().out
    assert cli.main(args) == 2


def test_tasks_constraints_and_cascade(pg: None) -> None:
    from sqlalchemy.exc import IntegrityError

    from app.modules.tasks.models import Task
    from app.modules.tasks.service import create_task, list_tasks

    with Session(get_engine()) as db:
        user = create_initial_user(db, email="t@example.com", password=PASSWORD, display_name="T")
        task = create_task(db, user, title="Paint")
        db.commit()
        assert task.created_at.utcoffset() is not None  # timestamptz round-trips aware
        assert list_tasks(db, user, search="PAI", limit=10, offset=0)[1] == 1  # ILIKE
        assert list_tasks(db, user, limit=10, offset=0)[1] == 1  # NULLS LAST ordering runs

        bad_rows = (
            {"status": "blocked"},
            {"priority": "urgent"},
            {"status": "done"},  # done without completed_at
            {"title": "  "},
        )
        for bad in bad_rows:
            db.add(Task(user_id=user.id, **{"title": "ok", **bad}))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

        db.delete(user)
        db.commit()
        assert db.scalar(text("SELECT count(*) FROM tasks")) == 0


def test_migration_0010_retires_projects_and_notes_and_keeps_tasks(pg: None) -> None:
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0009")
    rows = (
        "users (id, email, password_hash, display_name, created_at, updated_at)"
        " VALUES (:id, 'a@example.com', 'x', 'A', now(), now())",
        "projects (id, user_id, name, created_at, updated_at) VALUES (:id, :id, 'P', now(), now())",
        "notes (id, user_id, project_id, title, created_at, updated_at)"
        " VALUES (:id, :id, :id, 'N', now(), now())",
        "tasks (id, user_id, project_id, title, created_at, updated_at)"
        " VALUES (:id, :id, :id, 'Kept', now(), now())",
        "conversations (id, user_id, title, created_at, updated_at)"
        " VALUES (:id, :id, 'C', now(), now())",
        "assistant_actions (id, user_id, conversation_id, entity, entity_id, operation, created_at)"
        " SELECT gen_random_uuid(), :id, :id, entity, :id, 'create', now()"
        " FROM unnest(ARRAY['task', 'project', 'note', 'memory']) AS entity",
    )
    with get_engine().begin() as c:
        for row in rows:
            c.execute(text("INSERT INTO " + row), {"id": uuid.UUID(int=1)})
    command.upgrade(cfg, "head")
    with get_engine().begin() as c:
        assert c.execute(text("SELECT title FROM tasks")).scalars().all() == ["Kept"]
        entities = c.execute(text("SELECT entity FROM assistant_actions ORDER BY entity"))
        assert entities.scalars().all() == ["memory", "task"]
        assert c.scalar(text("SELECT to_regclass('projects')")) is None
        assert c.scalar(text("SELECT to_regclass('notes')")) is None


def test_ai_tables_constraints_and_usage_survives_conversation_delete(pg: None) -> None:
    from decimal import Decimal

    from sqlalchemy.exc import IntegrityError

    from app.ai import budget
    from app.ai.models import AiSettings, UsageRecord
    from app.ai.providers.base import Usage
    from app.modules.conversations import service as conversations
    from app.modules.conversations.models import Message

    catalog = get_catalog(get_settings())
    price = catalog.find("anthropic", "claude-opus-5-5")
    assert price is not None
    with Session(get_engine()) as db:
        user = create_initial_user(db, email="ai@example.com", password=PASSWORD, display_name="A")
        conversation = conversations.create_conversation(db, user)
        question = conversations.add_message(db, conversation, role="user", content="Hi")
        answer = conversations.add_message(db, conversation, role="assistant", content="Hello")
        record = budget.record_usage(
            db,
            user_id=user.id,
            conversation_id=conversation.id,
            message_id=answer.id,
            data=budget.UsageInput(
                "anthropic", price.id, Usage(1000, 500), "provider", "completed", 12
            ),
            catalog=catalog,
            price=price,
        )
        settings = AiSettings(
            user_id=user.id,
            provider="anthropic",
            model=price.id,
            monthly_budget_eur=Decimal("10"),
            max_output_tokens=4096,
        )
        db.add(settings)
        db.commit()
        assert question.created_at.utcoffset() is not None

        # NUMERIC sums and the JSON snapshot round-trip on PostgreSQL.
        assert budget.month_spent(db, user) == Decimal("0.014700")
        summary = budget.summarize(
            db,
            user,
            settings,
            get_settings().ai_warning_threshold_list,
            fx_estimated=catalog.fx.estimated,
        )
        assert summary.fx_estimated is True
        assert summary.spent_eur == 0.0147 and summary.by_model[0].requests == 1
        assert record.pricing["version"] == catalog.version
        assert record.pricing["usd_to_eur"] == str(catalog.usd_to_eur) == "1.05"
        assert record.pricing["fx_source"] == "catalog"
        assert record.pricing["fx_estimated"] is True and record.pricing["fx_as_of"] is None

        bad_rows = (
            Message(conversation_id=conversation.id, role="system", content="x"),
            Message(conversation_id=conversation.id, role="user", content="x", status="pending"),
            UsageRecord(
                user_id=user.id,
                provider="p",
                model="m",
                input_tokens=-1,
                output_tokens=0,
                usage_source="provider",
                cost=0,
                currency="EUR",
                pricing={},
                duration_ms=0,
                status="completed",
            ),
            UsageRecord(
                user_id=user.id,
                provider="p",
                model="m",
                input_tokens=0,
                output_tokens=0,
                usage_source="guessed",
                cost=0,
                currency="EUR",
                pricing={},
                duration_ms=0,
                status="completed",
            ),
        )
        for bad in bad_rows:
            db.add(bad)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        settings.max_output_tokens = 10
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Deleting the conversation removes its messages but keeps the money trail.
        db.delete(conversation)
        db.commit()
        db.refresh(record)
        assert record.conversation_id is None and record.message_id is None
        assert db.scalar(text("SELECT count(*) FROM messages")) == 0
        assert budget.month_spent(db, user) == Decimal("0.014700")

        db.delete(user)
        db.commit()
        assert db.scalar(text("SELECT count(*) FROM usage_records")) == 0
        assert db.scalar(text("SELECT count(*) FROM ai_settings")) == 0


def test_concurrent_writers_to_one_conversation_get_increasing_timestamps(
    pg: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The conversation row lock serializes writers.

    Writer A adds a message and keeps its transaction open. Writer B must wait for A's lock
    instead of reading the same last timestamp; once A commits, B gets the next value.
    """
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.modules.conversations import service as conversations
    from app.modules.conversations.models import Conversation, Message

    frozen = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(conversations, "utcnow", lambda: frozen)  # every write ties on the clock
    engine = get_engine()
    with Session(engine) as setup:
        user = create_initial_user(
            setup, email="order@example.com", password=PASSWORD, display_name="O"
        )
        conversation_id = conversations.create_conversation(setup, user).id
        setup.commit()

    writer_a = Session(engine)
    conversation_a = writer_a.get(Conversation, conversation_id)
    assert conversation_a is not None
    conversations.add_message(writer_a, conversation_a, role="user", content="A")  # not committed

    outcome: dict[str, object] = {}

    def writer_b() -> None:
        try:
            with Session(engine) as db:
                db.execute(text("SET LOCAL lock_timeout = '20s'"))
                conversation_b = db.get(Conversation, conversation_id)
                assert conversation_b is not None
                message = conversations.add_message(
                    db, conversation_b, role="assistant", content="B"
                )
                db.commit()
                outcome["created_at"] = message.created_at
        except BaseException as exc:  # reported to the main thread
            outcome["error"] = exc

    thread = threading.Thread(target=writer_b)
    thread.start()
    thread.join(timeout=1.5)
    blocked = thread.is_alive()
    writer_a.commit()
    writer_a.close()
    thread.join(timeout=30)

    assert not thread.is_alive() and "error" not in outcome, outcome
    assert blocked, "writer B must wait for writer A's lock on the conversation"
    with Session(engine) as db:
        stored = db.scalars(
            select(Message.created_at)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at)
        ).all()
    assert stored == [frozen, frozen + timedelta(microseconds=1)]  # distinct and increasing


def test_simultaneous_deliveries_store_one_event_and_one_job(pg: None) -> None:
    from app.modules.events.service import record_event

    n = 8
    with Session(get_engine()) as db:
        user_id = create_initial_user(
            db, email="events@example.com", password=PASSWORD, display_name="E"
        ).id
        db.commit()

    barrier = threading.Barrier(n)
    outcomes: list[tuple[uuid.UUID, bool]] = []

    def deliver(i: int) -> None:
        with Session(get_engine()) as db:
            user = db.get_one(User, user_id)
            barrier.wait()
            event, created = record_event(
                db, user, source="simulator", external_id="evt-1", kind="k", payload={"from": i}
            )
            db.commit()
            outcomes.append((event.id, created))

    threads = [threading.Thread(target=deliver, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert len(outcomes) == n and len({event_id for event_id, _ in outcomes}) == 1
    assert sum(created for _, created in outcomes) == 1
    with Session(get_engine()) as db:
        assert db.scalar(text("SELECT count(*) FROM events")) == 1
        assert db.scalar(text("SELECT count(*) FROM jobs")) == 1
        db.delete(db.get_one(User, user_id))
        db.commit()
        assert db.scalar(text("SELECT count(*) FROM jobs")) == 0


def test_first_requests_together_create_the_ai_settings_once(pg: None) -> None:
    n = 8
    config = get_settings()
    catalog = load_catalog(config.ai_pricing_file)
    with Session(get_engine()) as db:
        user_id = create_initial_user(
            db, email="settings@example.com", password=PASSWORD, display_name="S"
        ).id
        db.commit()
    barrier = threading.Barrier(n)

    def first_visit(_: int) -> str:
        with Session(get_engine()) as db:
            user = db.get_one(User, user_id)
            barrier.wait(timeout=30)
            model = get_ai_settings(db, user, config, catalog).model
            db.commit()
            return model

    with ThreadPoolExecutor(n) as pool:
        assert len(set(pool.map(first_visit, range(n)))) == 1


def add_jobs(count: int) -> None:
    with Session(get_engine()) as db:
        user = create_initial_user(
            db, email="jobs@example.com", password=PASSWORD, display_name="J"
        )
        for number in range(count):
            enqueue(db, user, kind="k", payload={"title": f"Task {number}"})
        db.commit()


def jobs_and_titles() -> tuple[list[tuple[str, int]], list[str]]:
    with Session(get_engine()) as db:
        jobs = [(job.status, job.attempts) for job in db.scalars(select(Job))]
        return jobs, sorted(db.scalars(select(Task.title)))


def test_simultaneous_workers_do_each_job_once(pg: None) -> None:
    add_jobs(40)
    barrier = threading.Barrier(4)
    done = [0] * 4

    def work(worker: int) -> None:
        barrier.wait()
        while run_next(get_session_opener(), {"k": write_task}):
            done[worker] += 1

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    jobs, titles = jobs_and_titles()
    assert jobs == [("done", 1)] * 40
    assert titles == sorted(f"Task {number}" for number in range(40))
    assert sum(done) == 40 and sum(count > 0 for count in done) > 1


def test_the_job_of_a_killed_process_is_done_once_by_another(pg: None) -> None:
    add_jobs(1)
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "tests.integration.doomed_worker"], stdout=subprocess.PIPE, text=True
    )
    try:
        assert process.stdout is not None and process.stdout.readline().strip() == "written"
    finally:
        process.kill()
        process.communicate()
    assert jobs_and_titles() == ([("running", 1)], [])  # its uncommitted task is gone

    opener = get_session_opener()
    assert run_next(opener, {"k": write_task}) is False  # its lease has not expired yet
    deadline = time.monotonic() + 20
    while not run_next(opener, {"k": write_task}):
        assert time.monotonic() < deadline, "nobody recovered the job"
        time.sleep(0.2)
    assert jobs_and_titles() == ([("done", 2)], ["Task 0"])


def test_a_worker_that_lost_its_lease_discards_its_work(pg: None) -> None:
    add_jobs(1)
    opener = get_session_opener()

    def stall(db: Session, job: Job) -> None:
        write_task(db, job)
        with opener() as other:
            other.execute(text("UPDATE jobs SET lease_until = now() - interval '1 second'"))
            other.commit()
        assert run_next(opener, {"k": write_task}) is True  # another worker does it meanwhile

    assert run_next(opener, {"k": stall}) is True
    assert jobs_and_titles() == ([("done", 2)], ["Task 0"])


def test_a_long_job_keeps_its_lease(pg: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue, "LEASE", timedelta(seconds=1))
    add_jobs(1)
    opener = get_session_opener()

    def slow(db: Session, job: Job) -> None:
        write_task(db, job)
        time.sleep(2.5)
        assert run_next(opener, {"k": write_task}) is False

    assert run_next(opener, {"k": slow}) is True
    assert jobs_and_titles() == ([("done", 1)], ["Task 0"])


def test_a_job_waits_for_the_end_of_the_quiet_hours(
    pg: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_jobs(1)
    quiet = {"quiet_start": clock_time(22), "quiet_end": clock_time(8)}
    with Session(get_engine()) as db:
        update_settings(db, db.scalars(select(User)).one(), quiet)  # Europe/Madrid
        db.commit()

    now = datetime(2027, 3, 27, 22, 0, tzinfo=UTC)  # the night the clocks go forward
    monkeypatch.setattr(queue, "utcnow", lambda: now)
    opener = get_session_opener()
    assert run_next(opener, {"k": write_task}) is False
    with Session(get_engine()) as db:
        assert db.scalars(select(Job.run_at)).one() == datetime(2027, 3, 28, 6, 0, tzinfo=UTC)
    assert jobs_and_titles() == ([("pending", 0)], [])

    now = datetime(2027, 3, 28, 6, 0, tzinfo=UTC)
    assert run_next(opener, {"k": write_task}) is True
    assert jobs_and_titles() == ([("done", 1)], ["Task 0"])


def test_two_workers_with_the_same_reminder_create_one_notice(pg: None) -> None:
    due = utcnow()
    with Session(get_engine()) as db:
        owner = create_initial_user(db, email="r@example.com", password=PASSWORD, display_name="R")
        kept = create_reminder(db, owner, text="Call mum", remind_at=due)
        # Deleted and restored: two jobs for one reminder.
        snapshot = snapshot_reminder(db, owner, kept)
        delete_reminder(db, owner, kept.id)
        restore_reminder(db, owner, snapshot)
        db.commit()

    opener = get_session_opener()
    with ThreadPoolExecutor(2) as pool:
        done = list(pool.map(lambda _: run_next(opener, HANDLERS), range(2)))
    assert done == [True, True]
    with Session(get_engine()) as db:
        owner = db.scalars(select(User)).one()
        items, total, unread = list_notifications(db, owner, limit=20, offset=0)
        assert ([n.text for n in items], total, unread) == (["Call mum"], 1, 1)
        mark_read(db, owner, [items[0].id])
        assert list_notifications(db, owner, limit=20, offset=0)[2] == 0
        assert set(db.scalars(select(Job.status))) == {"done"}


def test_the_audit_log_rejects_changes_and_chains_simultaneous_writers(pg: None) -> None:
    with Session(get_engine()) as db:
        owner = create_initial_user(db, email="a@example.com", password=PASSWORD, display_name="A")
        db.commit()
        owner_id = owner.id

    def write(number: int) -> None:
        with Session(get_engine()) as db:
            audit.record(db, owner_id, actor="owner", action=f"w{number}", outcome="executed")
            time.sleep(0.05)  # hold the transaction open, so the writers overlap
            db.commit()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(16)))
    with Session(get_engine()) as db:
        count, broken, _ = audit.verify(db)
        assert (count, broken) == (16, None)

    for statement in (
        "UPDATE audit_log SET outcome = 'denied'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with Session(get_engine()) as db, pytest.raises(Exception, match="append-only"):
            db.execute(text(statement))
    with Session(get_engine()) as db:
        assert audit.verify(db)[0] == 16


def _chat_with_proposals(count: int) -> tuple[uuid.UUID, uuid.UUID, list[tuple[uuid.UUID, str]]]:
    """An owner, a chat and tasks the assistant asked to create after reading the calendar."""
    with Session(get_engine()) as db:
        owner = create_initial_user(db, email="a@example.com", password=PASSWORD, display_name="A")
        chat = conversations.create_conversation(db, owner)
        db.commit()
        done = tools.Round("calendar")
        for number in range(count):
            call = ToolCall("c", "create_task", f'{{"title":"T{number}"}}')
            assert "needs_approval" in tools.run_tool(db, owner, call, chat.id, done)
        db.commit()
        return owner.id, chat.id, [(a.id, a.args_hash) for a in done.approvals]


def test_simultaneous_approvals_make_the_change_once(pg: None) -> None:
    owner_id, _, [(approval_id, args_hash)] = _chat_with_proposals(1)
    together = threading.Barrier(6)

    def approve(_: int) -> str:
        with Session(get_engine()) as db:
            owner = db.get_one(User, owner_id)
            together.wait(10)
            try:
                approval = tools.approve(db, owner, approval_id, args_hash)[0]
            except ApprovalAlreadyDecidedError:
                return "refused"
            time.sleep(0.1)  # the others are waiting for this one by now
            db.commit()
            return approval.status

    with ThreadPoolExecutor(6) as pool:
        assert sorted(pool.map(approve, range(6))) == ["approved"] + ["refused"] * 5
    with Session(get_engine()) as db:
        assert list(db.scalars(select(Task.title))) == ["T0"]
        assert db.scalars(select(Approval.action_id)).one() is not None


def test_approving_undoing_and_ending_a_reply_at_once_do_not_deadlock(pg: None) -> None:
    owner_id, chat_id, proposals = _chat_with_proposals(24)

    def approve_and_undo(proposal: tuple[uuid.UUID, str]) -> None:
        with Session(get_engine()) as db:
            owner = db.get_one(User, owner_id)
            _, action, error = tools.approve(db, owner, *proposal)
            assert action is not None and error is None
            action_id = action.id
            db.commit()
            actions.undo_action(db, owner, action_id)
            db.commit()

    def write(number: int) -> None:
        call = ToolCall("c", "create_task", f'{{"title":"Direct {number}"}}')
        outcome = tools.run_tools(get_session_opener(), owner_id, [call, call], chat_id)
        assert len(outcome.actions) == 2, outcome.results

    def end_reply(_: int) -> None:
        with Session(get_engine()) as db:
            chat = db.get_one(Conversation, chat_id)
            message = conversations.add_message(db, chat, role="assistant", content="Hi")
            ids = [approval_id for approval_id, _ in proposals]
            db.execute(update(Approval).where(Approval.id.in_(ids)).values(message_id=message.id))
            db.execute(update(AssistantAction).values(message_id=message.id))
            db.commit()

    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(approve_and_undo, proposal) for proposal in proposals]
        jobs += [pool.submit(write, number) for number in range(12)]
        jobs += [pool.submit(end_reply, number) for number in range(12)]
        for job in jobs:
            job.result(30)
    with Session(get_engine()) as db:
        owner = db.get_one(User, owner_id)
        assert db.query(Task).count() == 24  # the direct ones: the approved were undone
        page, total = approvals.list_approvals(db, owner, chat_id, limit=50, offset=0)
        assert total == 24 and {a.status for a in page} == {"approved"}
        assert audit.verify(db)[1] is None


def _mailbox() -> uuid.UUID:
    with Session(get_engine()) as db:
        owner = create_initial_user(db, email="o@example.com", password=PASSWORD, display_name="O")
        mailbox = Mailbox(user_id=owner.id, account="a", uid_validity=1, last_uid=0)
        db.add(mailbox)
        db.commit()
        return mailbox.id


def test_two_mail_readers_store_each_message_once(pg: None) -> None:
    mailbox_id = _mailbox()
    together = threading.Barrier(4)

    def read(_: int) -> int:
        stored = 0
        for uid in range(1, 21):
            together.wait(10)
            with Session(get_engine()) as db:
                fetched = Fetched(b"Subject: x\n\nHello", utcnow(), False)
                stored += mail.store(db, mailbox_id, 1, uid, fetched)
                db.commit()
        return stored

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(read, range(4))) == 20
    with Session(get_engine()) as db:
        assert sorted(db.scalars(select(Email.uid))) == list(range(1, 21))


def test_postgres_accepts_any_email(pg: None) -> None:
    """One it refused would stop the reading for ever."""
    hostile = (
        b"From: \xff\x00 <a\x00@b.test>\nReply-To: \x00\xfe@c.test\nMessage-ID: <\x00\xff>\n"
        b"References: \x00\xff\nSubject: =?utf-8?b?AO2ggP8=?= \x00\xff\n"
        b"Content-Type: multipart/mixed; boundary=b\n\n"
        b"--b\nContent-Type: text/plain; charset=utf-16-le\n\n\x00\xd8\x00\x00a\x00\n"
        b'--b\nContent-Disposition: attachment; filename="\x00\xff"\n\nx\n--b--'
    )
    mailbox_id = _mailbox()
    with Session(get_engine()) as db:
        assert mail.store(db, mailbox_id, 1, 1, Fetched(hostile, utcnow(), False))
        db.commit()
        assert db.scalars(select(Email.uid)).one() == 1


def test_saving_a_draft_twice_at_once_keeps_one(pg: None) -> None:
    mailbox_id = _mailbox()
    with Session(get_engine()) as db:
        mail.store(db, mailbox_id, 1, 1, Fetched(b"Subject: x\n\nHello", utcnow(), False))
        db.commit()
        email = db.scalars(select(Email)).one()
        email_id, user_id = email.id, email.user_id
    together = threading.Barrier(4)

    def save(number: int) -> None:
        with Session(get_engine()) as db:
            owner = db.get_one(User, user_id)
            together.wait(10)
            mail.save_draft(db, owner, email_id, f"Draft {number}")
            time.sleep(0.1)  # before it commits, where the others could slip in
            db.commit()

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(save, range(4)))
    with Session(get_engine()) as db:
        assert db.scalars(select(Draft.text)).one().startswith("Draft ")


def test_a_reply_approved_and_claimed_many_times_at_once_leaves_once(pg: None) -> None:
    mailbox_id = _mailbox()
    raw = b"From: a@example.com\nSubject: x\n\nHello"
    with Session(get_engine()) as db:
        mail.store(db, mailbox_id, 1, 1, Fetched(raw, utcnow(), False))
        mailbox = db.get_one(Mailbox, mailbox_id)
        mailbox.send_from = "me@example.com"
        email = db.scalars(select(Email)).one()
        owner = db.get_one(User, email.user_id)
        mail.save_draft(db, owner, email.id, "Hi")
        seen = replies.preview(db, owner, email.id).args_hash
        email_id, user_id, account = email.id, owner.id, mailbox.account
        db.commit()
    together = threading.Barrier(4)

    def approve(_: int) -> int:
        with Session(get_engine()) as db:
            owner = db.get_one(User, user_id)
            together.wait(10)
            try:
                replies.approve(db, owner, email_id, seen)
            except ReplyInProgressError:
                return 0
            time.sleep(0.1)
            db.commit()
            return 1

    def claim(_: int) -> uuid.UUID | None:
        with Session(get_engine()) as db:
            owner = db.get_one(User, user_id)
            together.wait(10)
            claimed = replies.claim(db, owner, account)
            time.sleep(0.1)
            db.commit()
            return claimed[0] if claimed else None

    def finish(number: int) -> None:
        with Session(get_engine()) as db:
            together.wait(10)
            if number % 2:
                replies.finish(db, reply_id, "sent")
            else:  # the page asks for the draft meanwhile
                try:
                    mail.save_draft(db, db.get_one(User, user_id), email_id, "Hi")
                except ReplyInProgressError:
                    return
            db.commit()

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(approve, range(4))) == 1
        (reply_id,) = [found for found in pool.map(claim, range(4)) if found]
        list(pool.map(finish, range(4)))
    with Session(get_engine()) as db:
        assert db.scalars(select(Reply.status)).one() == "sent"
        logged = db.scalars(select(AuditEntry.outcome).order_by(AuditEntry.seq)).all()
        assert logged[-2:] == ["approved", "executed"]


def test_files_added_at_once_stay_within_the_limit_and_go_with_the_reply(pg: None) -> None:
    mailbox_id = _mailbox()
    with Session(get_engine()) as db:
        raw = b"From: a@example.com\nSubject: x\n\nHello"
        mail.store(db, mailbox_id, 1, 1, Fetched(raw, utcnow(), False))
        mailbox = db.get_one(Mailbox, mailbox_id)
        mailbox.send_from = "me@example.com"
        email = db.scalars(select(Email)).one()
        owner = db.get_one(User, email.user_id)
        mail.save_draft(db, owner, email.id, "Hi")
        email_id, user_id, account = email.id, owner.id, mailbox.account
        db.commit()
    content = bytes(range(256)) * (files.MAX_BYTES // 512)  # half of the limit
    together = threading.Barrier(4)

    def add(_: int) -> int:
        with Session(get_engine()) as db:
            owner = db.get_one(User, user_id)
            together.wait(10)
            try:
                files.add_file(db, owner, email_id, "half.bin", content)
            except FilesTooLargeError:
                return 0
            db.commit()
            return 1

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(add, range(4))) == 2
    with Session(get_engine()) as db:
        owner = db.get_one(User, user_id)
        replies.approve(db, owner, email_id, replies.preview(db, owner, email_id).args_hash)
        db.commit()
        claimed = replies.claim(db, owner, account)
        db.commit()
        assert claimed is not None and claimed[1] is not None
        assert [part.get_content() for part in claimed[1].iter_attachments()] == [content] * 2
        replies.finish(db, claimed[0], "sent")
        db.commit()
        assert db.scalars(select(DraftFile.id)).all() == []


def _spender(daily: str, monthly: str) -> uuid.UUID:
    catalog = get_catalog(get_settings())
    with Session(get_engine()) as db:
        owner = create_initial_user(db, email="o@example.com", password=PASSWORD, display_name="O")
        settings = get_ai_settings(db, owner, get_settings(), catalog)
        settings.background_provider = "anthropic"
        settings.background_model = "claude-opus-5-5"
        settings.background_daily_eur = Decimal(daily)
        settings.monthly_budget_eur = Decimal(monthly)
        db.commit()
        return owner.id


def test_background_calls_at_once_do_not_spend_over_the_daily_limit(
    pg: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_id = _spender("0.10", "10")
    record_usage = budget.record_usage

    def slowly(*args: Any, **kwargs: Any) -> UsageRecord:
        time.sleep(0.1)  # between the check and the record, where the others could slip in
        return record_usage(*args, **kwargs)

    monkeypatch.setattr(budget, "record_usage", slowly)
    together = threading.Barrier(8)

    def work(_: int) -> str:
        # It uses its worst case, so a call that ends gives nothing back to the others.
        provider = FakeProvider("anthropic", reply("Hi", usage=Usage(1, 1000)))
        model = BackgroundModel(
            get_session_opener(),
            config=get_settings(),
            registry=cast(ProviderRegistry, FakeRegistry(provider)),
            load_catalog=lambda: get_catalog(get_settings()),
        )
        together.wait(10)
        try:
            # The worst case costs 0.021 euros, so four fit in the limit.
            model.complete(owner_id, system="", text="Hi", max_output_tokens=1000)
        except BudgetExceededError:
            return "refused"
        finally:
            model.close()
        return "done"

    with ThreadPoolExecutor(8) as pool:
        assert sorted(pool.map(work, range(8))) == ["done"] * 4 + ["refused"] * 4


def test_the_chat_and_the_background_do_not_count_on_the_same_money(pg: None) -> None:
    owner_id = _spender("5", "1")
    half = Decimal("0.6")  # each fits in the month alone, not both

    def chat() -> bool:
        with Session(get_engine()) as db:
            owner = db.get_one(User, owner_id)
            settings = db.get_one(AiSettings, owner_id)
            together.wait(10)
            budget.lock(db, settings)
            try:
                budget.check_request(db, owner, settings, half)
            except BudgetExceededError:
                return False
            time.sleep(0.05)
            budget.reserve_chat(settings, half, timedelta(minutes=5))
            db.commit()
            return True

    def background() -> bool:
        with Session(get_engine()) as db:
            owner = db.get_one(User, owner_id)
            settings = db.get_one(AiSettings, owner_id)
            together.wait(10)
            budget.lock(db, settings)
            try:
                budget.check_background(db, owner, settings, half)
            except BudgetExceededError:
                return False
            time.sleep(0.05)
            price = get_catalog(get_settings()).find("anthropic", "claude-opus-5-5")
            assert price is not None
            record = budget.record_usage(
                db,
                user_id=owner_id,
                conversation_id=None,
                message_id=None,
                data=budget.UsageInput(
                    "anthropic", price.id, Usage(1, 1), "estimated", "interrupted", 0
                ),
                catalog=get_catalog(get_settings()),
                price=price,
                background=True,
            )
            record.cost = half
            db.commit()
            return True

    for _ in range(10):
        together = threading.Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.submit(chat), pool.submit(background)
            assert [first.result(20), second.result(20)].count(True) == 1
        with Session(get_engine()) as db:
            budget.release_chat(db, owner_id)
            db.execute(delete(UsageRecord))
            db.commit()


def test_the_role_of_the_application_can_only_add_to_the_audit_log(
    pg: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    monkeypatch.setenv("POSTGRES_APP_PASSWORD", PASSWORD)
    get_settings.cache_clear()
    try:
        assert cli.main(["protect-database"]) == 0
        assert cli.main(["protect-database"]) == 0  # again with each update
        address = make_url(get_settings().database_url).set(username=APP_ROLE, password=PASSWORD)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert PASSWORD not in capsys.readouterr().out
    engine = create_engine(address)
    with Session(engine) as db:
        user = create_initial_user(db, email="a@example.com", password=PASSWORD, display_name="A")
        task = create_task(db, user, title="Water the plants")
        audit.record(db, user.id, actor="owner", action="t", outcome="executed")
        db.commit()
        task.title = "Water them"
        db.commit()
        db.delete(task)
        db.commit()
        assert audit.verify(db)[:2] == (1, None)
    for statement in (
        "UPDATE audit_log SET outcome = 'denied'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "ALTER TABLE audit_log DISABLE TRIGGER ALL",
        "DROP TABLE tasks",
        "CREATE TABLE mine (id int)",
        "UPDATE alembic_version SET version_num = '0001'",
        "CREATE ROLE another",
    ):
        with (
            Session(engine) as db,
            pytest.raises(ProgrammingError, match="permission denied|must be owner"),
        ):
            db.execute(text(statement))
    engine.dispose()


def test_a_device_keeps_its_notices_when_its_expired_session_is_purged(pg: None) -> None:
    with Session(get_engine()) as db:
        user = create_initial_user(db, email="a@example.com", password=PASSWORD, display_name="A")
        old = utcnow() - timedelta(days=30)
        session = UserSession(user_id=user.id, token_hash="old", csrf_token="x", expires_at=old)
        db.add(session)
        db.flush()
        device = {"endpoint": "https://push.example.com/1", "p256dh": "k", "auth": "a"}
        db.add(PushDevice(user_id=user.id, session_id=session.id, **device))
        db.commit()
        session_id = session.id
        login(
            db,
            email="a@example.com",
            password=PASSWORD,
            client_ip="127.0.0.1",
            settings=get_settings(),
        )
        db.commit()
        assert db.get(UserSession, session_id, populate_existing=True) is None
        assert db.scalars(select(PushDevice.session_id)).all() == [None]
