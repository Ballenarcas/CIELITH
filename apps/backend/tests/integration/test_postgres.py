"""Run against a real PostgreSQL: RUN_POSTGRES_TESTS=1 plus POSTGRES_* env.

These tests migrate the target database (including a downgrade to base), so only
point them at a disposable database. CI runs them in a service container.
"""

import os
import threading
import uuid
from collections.abc import Iterator

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.orm import Session

from alembic import command
from app.database.session import get_engine
from app.modules.users.service import UserExistsError, count_users, create_initial_user
from tests.conftest import PASSWORD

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
    from app.api.deps import get_catalog
    from app.core.config import get_settings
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
    from app.modules.users.models import User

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
