"""Messages get strictly increasing timestamps within a conversation.

The clock is controlled by patching the `utcnow` that `add_message` calls; nothing else
in the application sees the fake clock.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.conversations import service
from app.modules.conversations.models import Message
from app.modules.users.models import User
from tests.ai_fakes import FakeProvider, reply
from tests.test_ai_chat_api import URL, events, new_conversation, send, use

T = datetime(2026, 11, 13, 12, 0, 0, 500_000, tzinfo=UTC)
US = timedelta(microseconds=1)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock(T)
    monkeypatch.setattr(service, "utcnow", fake)
    return fake


def stored(db: Session, conversation_id: uuid.UUID) -> list[datetime]:
    """created_at values as stored, oldest first, normalized to aware UTC."""
    db.expire_all()
    rows = db.scalars(
        select(Message.created_at)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    ).all()
    return [service._as_utc(value) for value in rows]


# --- add_message ---------------------------------------------------------------------


def test_frozen_clock_gives_strictly_increasing_timestamps(
    db: Session, user: User, clock: Clock
) -> None:
    # T-ORD-1, T-ORD-3
    conversation = service.create_conversation(db, user)
    question = service.add_message(db, conversation, role="user", content="Q")
    answer = service.add_message(db, conversation, role="assistant", content="A")
    more = [service.add_message(db, conversation, role="user", content=f"{i}") for i in range(3)]

    assert stored(db, conversation.id) == [T, T + US, T + 2 * US, T + 3 * US, T + 4 * US]
    page, total = service.list_messages(db, user, conversation.id, limit=10, offset=0)
    assert total == 5
    assert [m.id for m in page] == [m.id for m in reversed([question, answer, *more])]


def test_clock_going_back_keeps_order_then_catches_up(
    db: Session, user: User, clock: Clock
) -> None:
    # T-ORD-2
    conversation = service.create_conversation(db, user)
    service.add_message(db, conversation, role="user", content="Q")
    clock.now = T - timedelta(seconds=10)
    service.add_message(db, conversation, role="assistant", content="A")
    clock.now = T + timedelta(seconds=5)
    service.add_message(db, conversation, role="user", content="Q2")

    assert stored(db, conversation.id) == [T, T + US, T + timedelta(seconds=5)]


def test_naive_and_aware_values_compare_as_utc(db: Session, user: User, clock: Clock) -> None:
    # T-ORD-4: SQLite hands back naive datetimes; other zones are converted.
    assert service._as_utc(datetime(2026, 1, 1, 12)) == datetime(2026, 1, 1, 12, tzinfo=UTC)
    plus_two = timezone(timedelta(hours=2))
    assert service._as_utc(datetime(2026, 1, 1, 14, tzinfo=plus_two)) == datetime(
        2026, 1, 1, 12, tzinfo=UTC
    )

    conversation = service.create_conversation(db, user)
    # A row later than the clock. It is written in UTC, as the application always does:
    # SQLite drops UTC offsets on write, so it cannot hold a non-UTC value faithfully.
    later = T + timedelta(minutes=1)
    db.add(Message(conversation_id=conversation.id, role="user", content="old", created_at=later))
    db.flush()
    service.add_message(db, conversation, role="assistant", content="A")  # no TypeError
    assert stored(db, conversation.id) == [T + timedelta(minutes=1), T + timedelta(minutes=1) + US]


def test_conversation_activity_uses_the_message_timestamp(
    db: Session, user: User, clock: Clock
) -> None:
    # T-ORD-5
    conversation = service.create_conversation(db, user)
    service.add_message(db, conversation, role="user", content="Q")
    message = service.add_message(db, conversation, role="assistant", content="A")
    assert service._as_utc(conversation.updated_at) == service._as_utc(message.created_at)
    assert service._as_utc(message.created_at) == T + US


def test_historical_rows_are_not_modified(db: Session, user: User, clock: Clock) -> None:
    # T-ORD-8: existing ties stay exactly as stored.
    conversation = service.create_conversation(db, user)
    old = T - timedelta(hours=1)
    for role in ("user", "assistant"):
        db.add(Message(conversation_id=conversation.id, role=role, content=role, created_at=old))
    db.flush()

    service.add_message(db, conversation, role="user", content="new")
    assert stored(db, conversation.id) == [old, old, T]


def test_other_conversations_do_not_affect_the_timestamp(
    db: Session, user: User, clock: Clock
) -> None:
    busy = service.create_conversation(db, user)
    clock.now = T + timedelta(hours=1)
    service.add_message(db, busy, role="user", content="later")
    clock.now = T
    fresh = service.create_conversation(db, user)
    service.add_message(db, fresh, role="user", content="Q")
    assert stored(db, fresh.id) == [T]  # strictly increasing per conversation, not globally


# --- API and provider context --------------------------------------------------------


def test_question_and_answer_are_listed_in_order(
    client: TestClient, csrf: str, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # T-ORD-6: with a frozen clock every question and its reply would tie without the fix.
    from app.core.config import get_settings

    monkeypatch.setenv("AI_REQUESTS_PER_MINUTE", "1000")
    get_settings.cache_clear()
    use(client, FakeProvider())
    for _ in range(20):
        conversation = new_conversation(client, csrf)
        assert events(send(client, csrf, conversation, "Q"))[-1][0] == "message_completed"
        items = client.get(f"{URL}/{conversation}/messages").json()["items"]
        assert [(m["role"], m["content"]) for m in items] == [
            ("assistant", "Hello there"),
            ("user", "Q"),
        ]


def test_provider_receives_the_history_in_order(
    client: TestClient, csrf: str, clock: Clock
) -> None:
    # T-ORD-7
    provider = FakeProvider(script=reply("A1"))
    use(client, provider)
    conversation = new_conversation(client, csrf)
    events(send(client, csrf, conversation, "Q1"))
    provider.script = reply("A2")
    events(send(client, csrf, conversation, "Q2"))

    assert [(m.role, m.content) for m in provider.requests[1].messages] == [
        ("user", "Q1"),
        ("assistant", "A1"),
        ("user", "Q2"),
    ]
