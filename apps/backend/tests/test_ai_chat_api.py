import asyncio
import json
import logging
import re
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from app.ai import budget
from app.ai.context import SPOKEN_NOTE
from app.ai.models import AiSettings, UsageRecord
from app.ai.orchestrator import active_turns, prepare_turn, run_turn
from app.ai.pricing import estimate_tokens, load_catalog
from app.ai.providers.base import ProviderError, TextDelta, Usage
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.providers.registry import get_provider_registry
from app.ai.schemas import AiSettingsOut
from app.ai.tools import MAX_CALLS_PER_ROUND, MAX_TOOL_ROUNDS, RESULT_MAX_CHARS
from app.api.deps import get_catalog
from app.api.v1.conversations import ReplyStream
from app.core.config import get_settings
from app.core.time import utcnow
from app.modules.conversations import service
from app.modules.conversations.models import Message
from app.modules.users.models import User
from tests.ai_fakes import (
    FakeProvider,
    FakeRegistry,
    ask_tools,
    catalog_with_unverified_anthropic,
    catalog_without_cache_prices,
    reply,
)
from tests.conftest import login
from tests.test_ai_providers import FakeOpenAI, delta, final

URL = "/api/v1/conversations"
SETTINGS = "/api/v1/ai/settings"
USAGE = "/api/v1/ai/usage"


def use(client: TestClient, *providers: FakeProvider) -> None:
    registry = FakeRegistry(*providers)
    client.app.dependency_overrides[get_provider_registry] = lambda: registry  # type: ignore[attr-defined]


@pytest.fixture
def unverified_anthropic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "pricing.json"
    path.write_text(catalog_with_unverified_anthropic().model_dump_json(exclude={"fx"}))
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()


def events(res: Any) -> list[tuple[str, dict[str, Any]]]:
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("text/event-stream")
    out = []
    for block in res.text.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        out.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def new_conversation(client: TestClient, csrf: str, **body: Any) -> str:
    res = client.post(URL, json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 201, res.text
    return str(res.json()["id"])


def send(client: TestClient, csrf: str, conversation: str, content: str | None = "Hi") -> Any:
    body = {} if content is None else {"content": content}
    return client.post(
        f"{URL}/{conversation}/messages/stream", json=body, headers={"X-CSRF-Token": csrf}
    )


def messages(db: Session) -> list[tuple[str, str, str]]:
    rows = db.scalars(select(Message).order_by(Message.created_at, Message.id)).all()
    return [(m.role, m.content, m.status) for m in rows]


# --- conversations -------------------------------------------------------------------


def test_conversation_crud_and_pagination(client: TestClient, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}
    first = new_conversation(client, csrf)
    second = new_conversation(client, csrf, title="  Trip ideas ")
    assert client.get(f"{URL}/{first}").json()["title"] == "New conversation"
    assert client.get(f"{URL}/{second}").json()["title"] == "Trip ideas"

    renamed = client.patch(f"{URL}/{first}", json={"title": "Budget"}, headers=headers)
    assert renamed.status_code == 200 and renamed.json()["title"] == "Budget"
    listed = client.get(URL, params={"q": "bud"}).json()
    assert [c["title"] for c in listed["items"]] == ["Budget"]
    page = client.get(URL, params={"limit": 1, "offset": 1}).json()
    assert (len(page["items"]), page["total"]) == (1, 2)

    for bad in ({"title": " "}, {"title": "x" * 201}, {"title": None}, {}):
        assert client.patch(f"{URL}/{first}", json=bad, headers=headers).status_code == 422
    assert client.post(URL, json={"user_id": str(uuid.uuid4())}, headers=headers).status_code == 422

    assert client.delete(f"{URL}/{first}", headers=headers).status_code == 204
    assert client.get(f"{URL}/{first}").status_code == 404
    assert client.get(URL).json()["total"] == 1


def test_requires_authentication_and_csrf(client: TestClient, user: User) -> None:
    some = f"{URL}/{uuid.uuid4()}"
    for res in (
        client.get(URL),
        client.post(URL, json={}),
        client.get(f"{some}/messages"),
        client.post(f"{some}/messages/stream", json={"content": "x"}),
        client.get(SETTINGS),
        client.patch(SETTINGS, json={}),
        client.get(USAGE),
    ):
        assert res.status_code == 401
    login(client)
    assert client.post(URL, json={}).status_code == 403
    assert client.patch(SETTINGS, json={"max_output_tokens": 500}).status_code == 403


def test_foreign_conversations_are_invisible(
    client: TestClient, csrf: str, db: Session, other_user: User
) -> None:
    headers = {"X-CSRF-Token": csrf}
    use(client, FakeProvider())
    theirs = service.create_conversation(db, other_user, title="Private")
    service.add_message(db, theirs, role="user", content="secret")
    url = f"{URL}/{theirs.id}"

    assert client.get(URL).json()["total"] == 0
    for res in (
        client.get(url),
        client.patch(url, json={"title": "Hijacked"}, headers=headers),
        client.delete(url, headers=headers),
        client.get(f"{url}/messages"),
        send(client, csrf, str(theirs.id)),
    ):
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "not_found"
    assert messages(db) == [("user", "secret", "completed")]
    assert not active_turns._started  # the refused stream released its slot


# --- streaming -----------------------------------------------------------------------


def test_stream_persists_reply_and_accounts_for_usage(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    provider = FakeProvider(script=reply("Hel", "lo ", "Robin", usage=Usage(1000, 500)))
    use(client, provider)
    conversation = new_conversation(client, csrf)

    stream = events(send(client, csrf, conversation, "  What is CIELITH?\nMore detail.  "))
    names = [name for name, _ in stream]
    assert names == [
        "message_started",
        "content_delta",
        "content_delta",
        "content_delta",
        "usage",
        "message_completed",
    ]
    started, usage, done = stream[0][1], stream[-2][1], stream[-1][1]
    assert started["provider"] == "openai" and started["model"] == "gpt-6-luna"
    assert started["user_message"]["content"] == "What is CIELITH?\nMore detail."
    assert started["conversation"]["title"] == "What is CIELITH?"  # named after the question
    assert "".join(d["text"] for n, d in stream if n == "content_delta") == "Hello Robin"
    assert done["message"]["content"] == "Hello Robin"
    assert done["message"]["status"] == "completed" and done["truncated"] is False

    # gpt-6-luna catalog prices: 1000 input at $0.10/M + 500 output at $0.50/M = $0.00035,
    # x 1.05 = EUR 0.0003675, rounded half-up to 0.000368.
    assert usage["usage_source"] == "provider"
    assert (usage["input_tokens"], usage["output_tokens"]) == (1000, 500)
    assert usage["cost"] == pytest.approx(0.000368)
    assert done["budget"]["spent_eur"] == pytest.approx(0.000368)
    assert done["budget"]["budget_eur"] == 10.0 and done["budget"]["reached"] == []
    assert done["budget"]["fx_estimated"] is True  # shipped catalog: undated rate

    record = db.scalars(select(UsageRecord)).one()
    assert record.user_id == user.id and str(record.conversation_id) == conversation
    assert str(record.message_id) == done["message"]["id"]
    assert record.cost == Decimal("0.000368") and record.currency == "EUR"
    pricing = dict(record.pricing)
    cache_read = pricing.pop("cache_read_per_mtok_usd")
    cache_write = pricing.pop("cache_write_per_mtok_usd")
    assert isinstance(cache_read, str) and Decimal(cache_read) == Decimal("0.01")
    assert isinstance(cache_write, str) and Decimal(cache_write) == Decimal("0.125")
    assert pricing == {
        "version": get_catalog(get_settings()).version,
        "input_per_mtok_usd": "0.1",
        "output_per_mtok_usd": "0.5",
        "usd_to_eur": "1.05",
        "fx_source": "catalog",
        "fx_reference": "parity fallback: no verified reference rate configured",
        "fx_as_of": None,
        "fx_estimated": True,
        "fx_stale": False,
        "fx_base_usd_to_eur": "1",
        "fx_floor_applied": False,
        "fx_margin": "0.05",
    }
    assert record.status == "completed" and record.duration_ms >= 0

    listed = client.get(f"{URL}/{conversation}/messages").json()
    assert [(m["role"], m["status"]) for m in listed["items"]] == [
        ("assistant", "completed"),
        ("user", "completed"),
    ]
    assert not active_turns._started


def test_provider_receives_bounded_alternating_context(
    client: TestClient, csrf: str, db: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    send(client, csrf, conversation, "First question")
    send(client, csrf, conversation, "Second question")

    request = provider.requests[-1]
    assert [(m.role, m.content) for m in request.messages] == [
        ("user", "First question"),
        ("assistant", "Hello there"),
        ("user", "Second question"),
    ]
    assert "Owner" in request.system and "write tools" in request.system.replace("\n", " ")
    assert "Today is 20" in request.system  # the user's calendar day, for date ranges
    assert [t.name for t in request.tools] == [
        "list_memories",
        "list_tasks",
        "list_reminders",
        "create_task",
        "update_task",
        "delete_task",
        "create_memory",
        "update_memory",
        "create_reminder",
        "delete_reminder",
    ]
    assert request.model == "gpt-6-luna" and request.max_output_tokens == 4096
    # Not AI_REQUEST_TIMEOUT_SECONDS (120): a model can think in silence for longer than that.
    assert request.timeout_seconds == 600.0
    assert request.temperature is None  # the model does not accept it
    assert request.reasoning_effort == "medium"  # from the catalog, sent explicitly

    # A small context budget keeps only the newest turns, starting with a user message.
    monkeypatch.setenv("AI_CONTEXT_MAX_CHARS", "1000")
    get_settings.cache_clear()
    send(client, csrf, conversation, "x" * 990)
    assert [m.role for m in provider.requests[-1].messages] == ["user"]


def test_missing_credentials_refuse_before_anything_is_stored(
    client: TestClient, csrf: str, db: Session
) -> None:
    conversation = new_conversation(client, csrf)  # real registry, no API keys in tests
    res = send(client, csrf, conversation)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "provider_not_configured"
    assert "API key" in res.json()["error"]["message"]
    assert messages(db) == []
    assert db.scalars(select(UsageRecord)).all() == []
    assert not active_turns._started


def test_provider_failure_before_output_then_retry(
    client: TestClient, csrf: str, db: Session
) -> None:
    provider = FakeProvider(script=[ProviderError("rate_limit", "openai", "RateLimitError")])
    use(client, provider)
    conversation = new_conversation(client, csrf)

    stream = events(send(client, csrf, conversation, "Hello?"))
    assert [n for n, _ in stream] == ["message_started", "error"]
    error = stream[-1][1]
    assert error["code"] == "provider_rate_limit" and error["retryable"] is True
    assert "RateLimitError" not in json.dumps(error)  # SDK detail stays in the server log
    assert error["message_saved"] is None
    assert messages(db) == [("user", "Hello?", "completed")]
    assert db.scalars(select(UsageRecord)).all() == []  # nothing was produced or billed

    # Retrying answers the stored question instead of storing it a second time.
    provider.script = reply("Now it works")
    retry = events(send(client, csrf, conversation, None))
    assert retry[0][1]["user_message"] is None
    assert retry[-1][0] == "message_completed"
    assert messages(db) == [
        ("user", "Hello?", "completed"),
        ("assistant", "Now it works", "completed"),
    ]
    again = send(client, csrf, conversation, None)
    assert again.status_code == 409 and again.json()["error"]["code"] == "nothing_to_answer"


@pytest.mark.parametrize("kind", ["timeout", "unavailable"])
def test_failure_mid_stream_keeps_partial_reply_marked_as_error(
    client: TestClient, csrf: str, db: Session, kind: Any
) -> None:
    script = [TextDelta("Partial ans"), ProviderError(kind, "openai")]
    use(client, FakeProvider(script=script))
    conversation = new_conversation(client, csrf)
    stream = events(send(client, csrf, conversation))

    assert [n for n, _ in stream] == ["message_started", "content_delta", "usage", "error"]
    assert stream[-1][1]["code"] == f"provider_{kind}"
    assert stream[-1][1]["message_saved"]["status"] == "error"
    assert messages(db)[-1] == ("assistant", "Partial ans", "error")
    usage = stream[-2][1]
    assert usage["usage_source"] == "estimated" and usage["status"] == "error"
    # ceil(11 characters / 3). After a timeout, all it could: what it thought was billed too.
    limit = db.scalars(select(AiSettings.max_output_tokens)).one()
    assert usage["output_tokens"] == (limit if kind == "timeout" else 4)

    # A broken reply is not replayed to the model on the next turn.
    provider = FakeProvider()
    use(client, provider)
    send(client, csrf, conversation, "Again")
    assert [m.role for m in provider.requests[0].messages] == ["user"]
    assert provider.requests[0].messages[0].content == "Hi\n\nAgain"


def test_truncated_and_refused_replies_are_not_reported_as_complete(
    client: TestClient, csrf: str, db: Session
) -> None:
    conversation = new_conversation(client, csrf)
    use(client, FakeProvider(script=reply("Cut off he", stop="max_tokens")))
    truncated = events(send(client, csrf, conversation))
    assert truncated[-1][0] == "message_completed" and truncated[-1][1]["truncated"] is True
    assert truncated[-1][1]["message"]["status"] == "truncated"

    use(client, FakeProvider(script=reply(stop="refusal")))
    refused = events(send(client, csrf, conversation, "Another"))
    assert refused[-1][0] == "error" and refused[-1][1]["code"] == "refused"
    assert refused[-1][1]["retryable"] is False
    assert refused[-2][0] == "usage" and refused[-2][1]["usage_source"] == "provider"


def test_unreported_usage_is_estimated_and_labelled(
    client: TestClient, csrf: str, db: Session
) -> None:
    use(client, FakeProvider(script=reply("Twelve chars", usage=None)))
    stream = events(send(client, csrf, new_conversation(client, csrf)))
    usage = stream[-2][1]
    assert usage["usage_source"] == "estimated" and usage["output_tokens"] == 4
    assert usage["input_tokens"] > 0
    summary = client.get(USAGE).json()
    assert summary["estimated_eur"] == pytest.approx(summary["spent_eur"])
    assert summary["spent_eur"] > 0


def test_cancelled_stream_stores_an_interrupted_reply(db: Session, user: User) -> None:
    provider = FakeProvider(script=reply("One ", "two ", "three"))
    conversation = service.create_conversation(db, user)
    turn = prepare_turn(
        db,
        user,
        conversation.id,
        "Count",
        config=get_settings(),
        registry=FakeRegistry(provider),  # type: ignore[arg-type]
        catalog=get_catalog(get_settings()),
    )
    active_turns.acquire(user.id, stale_after=60)

    async def consume_two_then_disconnect() -> list[str]:
        stream = run_turn(turn, lambda: nullcontext(db))
        seen = [(await anext(stream))[0], (await anext(stream))[0]]
        await stream.aclose()  # what the server does when the client goes away
        return seen

    assert asyncio.run(consume_two_then_disconnect()) == ["message_started", "content_delta"]
    assert messages(db) == [("user", "Count", "completed"), ("assistant", "One ", "interrupted")]
    record = db.scalars(select(UsageRecord)).one()
    assert (record.status, record.usage_source) == ("interrupted", "estimated")
    assert not active_turns._started

    # Disconnecting before the provider was even called records no usage at all.
    turn2 = prepare_turn(
        db,
        user,
        conversation.id,
        "Again",
        config=get_settings(),
        registry=FakeRegistry(provider),  # type: ignore[arg-type]
        catalog=get_catalog(get_settings()),
    )

    async def disconnect_immediately() -> None:
        stream = run_turn(turn2, lambda: nullcontext(db))
        await anext(stream)
        await stream.aclose()

    asyncio.run(disconnect_immediately())
    assert len(db.scalars(select(UsageRecord)).all()) == 1


def _prepared(db: Session, user: User, provider: FakeProvider) -> Any:
    conversation = service.create_conversation(db, user)
    return prepare_turn(
        db,
        user,
        conversation.id,
        "Count",
        config=get_settings(),
        registry=FakeRegistry(provider),  # type: ignore[arg-type]
        catalog=get_catalog(get_settings()),
    )


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_client_gone_before_the_stream_starts_frees_the_slot(
    db: Session, user: User, spec_version: str
) -> None:
    turn = _prepared(db, user, FakeProvider())
    active_turns.acquire(user.id, stale_after=60)
    reserved = select(AiSettings.chat_reserved_eur)
    assert db.scalars(reserved).one() is not None

    async def receive() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def send(_: Any) -> None:
        raise OSError("client went away")  # before the response even started

    async def serve() -> None:
        scope = {"type": "http", "asgi": {"spec_version": spec_version}}
        await ReplyStream(turn, lambda: nullcontext(db))(scope, receive, send)

    with pytest.raises((ClientDisconnect, OSError)):
        asyncio.run(serve())
    assert not active_turns._started  # the next message is not refused as "in progress"
    assert db.scalars(reserved).one() is None  # nor its cost counted until it expires
    assert messages(db) == [("user", "Count", "completed")]  # the provider was never called


def test_a_final_write_that_fails_after_commit_is_not_stored_twice(
    db: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _prepared(db, user, FakeProvider(script=reply("Done")))
    active_turns.acquire(user.id, stale_after=60)

    def broken_summary(*_: Any, **__: Any) -> Any:
        raise RuntimeError("database went away after the commit")

    monkeypatch.setattr(budget, "summarize", broken_summary)

    async def consume() -> None:
        async for _ in run_turn(turn, lambda: nullcontext(db)):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(consume())
    assert messages(db) == [("user", "Count", "completed"), ("assistant", "Done", "completed")]
    assert len(db.scalars(select(UsageRecord)).all()) == 1
    assert not active_turns._started


def test_throttling(client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch) -> None:
    use(client, FakeProvider())
    conversation = new_conversation(client, csrf)

    active_turns.acquire(uuid.UUID(client.get("/api/v1/auth/me").json()["user"]["id"]), 60)
    busy = send(client, csrf, conversation)
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "generation_in_progress"
    active_turns._started.clear()

    monkeypatch.setenv("AI_REQUESTS_PER_MINUTE", "2")
    get_settings.cache_clear()
    assert send(client, csrf, conversation).status_code == 200
    assert send(client, csrf, conversation, "Two").status_code == 200
    limited = send(client, csrf, conversation, "Three")
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0

    too_long = send(client, csrf, conversation, "x" * 16_001)
    assert too_long.status_code == 422
    assert send(client, csrf, conversation, "   ").status_code == 422


# --- budget --------------------------------------------------------------------------


def spend(db: Session, user: User, cost: str, *, when: datetime | None = None, **kw: Any) -> None:
    catalog = get_catalog(get_settings())
    record = budget.record_usage(
        db,
        user_id=user.id,
        conversation_id=None,
        message_id=None,
        data=budget.UsageInput(
            provider=kw.get("provider", "anthropic"),
            model=kw.get("model", "claude-opus-5-5"),
            usage=Usage(10, 10),
            source=kw.get("source", "provider"),
            status="completed",
            duration_ms=1,
        ),
        catalog=catalog,
        price=catalog.providers["anthropic"].models[0],
    )
    record.cost = Decimal(cost)
    if when is not None:
        record.created_at = when
    db.flush()


def test_monthly_aggregation_and_thresholds(
    client: TestClient, csrf: str, db: Session, user: User, other_user: User
) -> None:
    last_month = budget.month_start() - timedelta(days=1)
    spend(db, user, "3.00")
    spend(db, user, "2.50", source="estimated", provider="openai", model="gpt-6.1-terra")
    spend(db, user, "9.00", when=last_month)  # a previous month does not count
    spend(db, other_user, "7.00")  # neither does someone else's usage

    summary = client.get(USAGE).json()
    assert summary["month"] == datetime.now(UTC).strftime("%Y-%m")
    assert summary["spent_eur"] == pytest.approx(5.5)
    assert summary["estimated_eur"] == pytest.approx(2.5)
    assert summary["remaining_eur"] == pytest.approx(4.5)
    assert summary["percent"] == pytest.approx(55.0)
    assert (summary["thresholds"], summary["reached"]) == ([50, 80, 100], [50])
    assert summary["blocked"] is False and summary["requests"] == 2
    assert summary["fx_estimated"] is True
    assert [(m["provider"], m["cost_eur"]) for m in summary["by_model"]] == [
        ("anthropic", 3.0),
        ("openai", 2.5),
    ]

    spend(db, user, "4.50")
    full = client.get(USAGE).json()
    assert full["reached"] == [50, 80, 100] and full["blocked"] is True
    assert full["remaining_eur"] == 0.0


def test_budget_blocks_requests_until_raised_or_disabled(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    headers = {"X-CSRF-Token": csrf}
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    # gpt-6.3-astra's worst case (4 096 output tokens at $40/M, about EUR 0.17) exceeds 1 cent.
    client.patch(SETTINGS, json={"model": "gpt-6.3-astra"}, headers=headers)
    spend(db, user, "9.99")  # 1 cent left

    blocked = send(client, csrf, conversation, "Am I blocked?")
    assert blocked.status_code == 402
    body = blocked.json()["error"]
    assert body["code"] == "budget_exceeded"
    assert "€10.00" in body["message"] and "€9.99" in body["message"]
    assert provider.requests == [] and messages(db) == []  # nothing sent, nothing stored
    assert not active_turns._started

    raised = client.patch(SETTINGS, json={"monthly_budget_eur": 15}, headers=headers)
    assert raised.status_code == 200 and raised.json()["monthly_budget_eur"] == 15.0
    assert send(client, csrf, conversation, "Now?").status_code == 200

    client.patch(SETTINGS, json={"monthly_budget_eur": 5}, headers=headers)
    assert send(client, csrf, conversation, "Blocked again").status_code == 402
    disabled = client.patch(SETTINGS, json={"hard_limit_enabled": False}, headers=headers)
    assert disabled.json()["hard_limit_enabled"] is False
    assert send(client, csrf, conversation, "Cap is off").status_code == 200
    usage = client.get(USAGE).json()
    assert usage["blocked"] is False and usage["percent"] > 100  # still reported honestly


def test_worst_case_estimate_uses_the_output_limit(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    headers = {"X-CSRF-Token": csrf}
    use(client, FakeProvider())
    conversation = new_conversation(client, csrf)
    client.patch(SETTINGS, json={"model": "gpt-6.3-astra"}, headers=headers)
    # The worst case covers every call a turn may make (up to three, each with
    # the output limit, and the later ones re-sending output and tool results).
    # gpt-6.3-astra with 32 000 output tokens is about EUR 5: more than the EUR 1.50 left.
    spend(db, user, "8.50")
    client.patch(SETTINGS, json={"max_output_tokens": 32000}, headers=headers)
    assert send(client, csrf, conversation).status_code == 402
    # With 4 096 output tokens it is about EUR 0.85, which fits.
    client.patch(SETTINGS, json={"max_output_tokens": 4096}, headers=headers)
    assert send(client, csrf, conversation).status_code == 200


@pytest.mark.parametrize(("rate", "status"), [("1.0", 200), ("1.8", 402)])
def test_fx5_worst_case_reservation_uses_the_effective_rate(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    rate: str,
    status: int,
) -> None:
    """FX-5: the pre-request check converts the worst case at the effective rate.

    gpt-6.3-astra, 4 096 output tokens, three possible calls: about EUR 0.81 at 1.0 and EUR 1.46
    at 1.8. With EUR 1.10 left it fits at 1.0 but not at 1.8. A check that ignored the rate
    would accept both.
    """
    monkeypatch.setenv("AI_USD_TO_EUR", rate)
    monkeypatch.setenv("AI_USD_TO_EUR_AS_OF", (utcnow() - timedelta(days=1)).date().isoformat())
    monkeypatch.setenv("AI_FX_MARGIN", "0")
    get_settings.cache_clear()
    headers = {"X-CSRF-Token": csrf}
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    client.patch(
        SETTINGS, json={"model": "gpt-6.3-astra", "max_output_tokens": 4096}, headers=headers
    )
    assert client.get(SETTINGS).json()["usd_to_eur"] == float(rate)  # dated: no floor, no margin
    spend(db, user, "8.90")

    res = send(client, csrf, conversation, "Fits?")
    assert res.status_code == status
    if status == 402:
        assert res.json()["error"]["code"] == "budget_exceeded"
        assert provider.requests == [] and messages(db) == []  # refused before anything


RATE_KEY = re.compile(r"(_to_eur$|rate)", re.IGNORECASE)


def rate_keys(value: Any, path: str = "") -> set[str]:
    """Every key, at any depth, whose name looks like an exchange rate."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else key
            if RATE_KEY.search(key):
                found.add(here)
            found |= rate_keys(item, here)
    elif isinstance(value, list):
        for item in value:
            found |= rate_keys(item, f"{path}[]")
    return found


def test_fx10_single_effective_rate(client: TestClient, csrf: str, db: Session, user: User) -> None:
    """FX-10: one authoritative USD->EUR rate is published: the top-level `usd_to_eur` of the
    settings. `fx` explains it without carrying a second rate; usage and the stream carry
    EUR amounts and `fx_estimated` only. Other fields are deliberately not pinned."""
    spend(db, user, "1.00")
    use(client, FakeProvider(script=reply("Hi", usage=Usage(1000, 500))))
    stream = events(send(client, csrf, new_conversation(client, csrf)))

    assert rate_keys(client.get(SETTINGS).json()) == {"usd_to_eur"}
    assert rate_keys(client.get(USAGE).json()) == set()
    assert rate_keys([data for _, data in stream]) == set()
    assert stream[-1][1]["budget"]["fx_estimated"] is True  # explained, not re-stated


# --- settings ------------------------------------------------------------------------


@pytest.mark.usefixtures("unverified_anthropic")
def test_settings_show_status_without_credentials(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-secret-value")
    get_settings.cache_clear()
    get_provider_registry.cache_clear()

    res = client.get(SETTINGS)
    assert res.status_code == 200
    assert "sk-ant" not in res.text and "secret" not in res.text and "api_key" not in res.text
    body = res.json()
    # A new user gets the verified default, not the provider that has a key.
    assert (body["provider"], body["model"]) == ("openai", "gpt-6-luna")
    assert body["monthly_budget_eur"] == 10.0 and body["hard_limit_enabled"] is True
    assert body["usd_to_eur"] == 1.05  # the effective rate every cost path uses
    assert body["fx"] == {
        "source": "catalog",
        "reference": "parity fallback: no verified reference rate configured",
        "as_of": None,
        "estimated": True,
        "stale": False,
        "margin": 0.05,
        "max_age_days": 30,
    }
    assert body["warning_thresholds"] == [50, 80, 100] and body["max_output_tokens"] == 4096
    providers = {p["id"]: p for p in body["providers"]}
    anthropic, openai = providers["anthropic"], providers["openai"]
    # A key alone does not make a provider available: it has no verified model.
    assert anthropic["configured"] is True and anthropic["available"] is False
    assert anthropic["default_model"] is None  # claude-opus-5-6 is configured but unverified
    assert openai["configured"] is False and openai["available"] is False
    assert openai["default_model"] == "gpt-6-luna"
    assert {m["id"] for m in anthropic["models"]} == {
        "claude-fable-5-2",
        "claude-opus-5-6",
        "claude-opus-5-5",
        "claude-sonnet-5-6",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    }
    for model in anthropic["models"]:
        # V10/V14: unverified, so unavailable even with a key, with nothing published as usable.
        assert model["available"] is False
        assert model["unavailable_reason"] == "metadata_unverified"
        assert model["warnings"] == ["live_access_unverified"]
        assert model["verification"] == {
            "metadata": "unverified",
            "live_access": "unverified",
            "last_checked_on": None,
        }
        for key in (
            "input_per_mtok_usd",
            "output_per_mtok_usd",
            "context_window_tokens",
            "max_output_tokens",
            "reasoning_efforts",
            "default_reasoning_effort",
        ):
            assert key in model and model[key] is None  # explicit JSON null, never 0
    luna = next(m for m in openai["models"] if m["id"] == "gpt-6-luna")
    assert luna == {
        "id": "gpt-6-luna",
        "label": "GPT-6 Luna",
        "available": False,
        "unavailable_reason": "provider_not_configured",  # verified, but no OpenAI key here
        "warnings": ["live_access_unverified"],
        "verification": {
            "metadata": "verified",
            "live_access": "unverified",
            "last_checked_on": "2026-12-25",
        },
        "input_per_mtok_usd": 0.1,
        "output_per_mtok_usd": 0.5,
        "context_window_tokens": 1050000,
        "max_output_tokens": 128000,
        "reasoning_efforts": ["none", "low", "medium", "high", "xhigh", "max"],
        "default_reasoning_effort": "medium",
    }
    assert [m["id"] for m in openai["models"]] == [
        "gpt-6.3-astra",
        "gpt-6.2-sol",
        "gpt-6.1-terra",
        "gpt-6-luna",
    ]
    assert AiSettingsOut.model_validate(body).providers[0].models[0].input_per_mtok_usd is None
    assert "sk-ant" not in repr(get_settings())


@pytest.mark.usefixtures("unverified_anthropic")
def test_unverified_model_is_unavailable_with_or_without_a_key(
    client: TestClient, csrf: str
) -> None:
    # No keys at all: unverified still wins over provider_not_configured (V10 priority).
    body = client.get(SETTINGS).json()
    providers = {p["id"]: p for p in body["providers"]}
    assert {m["unavailable_reason"] for m in providers["anthropic"]["models"]} == {
        "metadata_unverified"
    }
    assert {m["unavailable_reason"] for m in providers["openai"]["models"]} == {
        "provider_not_configured"
    }

    use(client, FakeProvider())  # OpenAI key present
    body = client.get(SETTINGS).json()
    openai = next(p for p in body["providers"] if p["id"] == "openai")
    assert openai["available"] is True
    assert all(m["available"] and m["unavailable_reason"] is None for m in openai["models"])
    assert all(m["warnings"] == ["live_access_unverified"] for m in openai["models"])


def test_dated_rate_is_reported_and_used_for_every_cost(
    client: TestClient, csrf: str, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = (utcnow() - timedelta(days=1)).date()
    monkeypatch.setenv("AI_USD_TO_EUR", "0.92")
    monkeypatch.setenv("AI_USD_TO_EUR_AS_OF", as_of.isoformat())
    monkeypatch.setenv("AI_FX_MARGIN", "0")
    get_settings.cache_clear()

    body = client.get(SETTINGS).json()
    assert body["usd_to_eur"] == 0.92
    assert body["fx"] == {
        "source": "environment",
        "reference": "environment variable AI_USD_TO_EUR",
        "as_of": as_of.isoformat(),
        "estimated": False,
        "stale": False,
        "margin": 0.0,
        "max_age_days": 30,
    }
    assert client.get(USAGE).json()["fx_estimated"] is False

    use(client, FakeProvider(script=reply("Hi", usage=Usage(1000, 500))))
    stream = events(send(client, csrf, new_conversation(client, csrf)))
    # gpt-6-luna: $0.00035 at the dated 0.92 rate without margin = EUR 0.000322, the rate
    # the settings report.
    assert stream[-2][1]["cost"] == pytest.approx(0.000322)
    assert stream[-1][1]["budget"]["fx_estimated"] is False
    record = db.scalars(select(UsageRecord)).one()
    assert record.cost == Decimal("0.000322")
    assert record.pricing["usd_to_eur"] == "0.92"
    assert record.pricing["fx_as_of"] == as_of.isoformat()


def settings_row(db: Session) -> dict[str, Any]:
    """Every column of the user's ai_settings row, re-read from the database."""
    db.expire_all()
    row = db.scalars(select(AiSettings)).one()
    return {column.key: getattr(row, column.key) for column in AiSettings.__table__.columns}


def code_of(res: Any) -> str:
    return str(res.json()["error"]["code"])


def test_switching_model_within_the_verified_catalog(
    client: TestClient, csrf: str, db: Session
) -> None:
    headers = {"X-CSRF-Token": csrf}
    openai = FakeProvider(script=reply("From OpenAI", usage=Usage(2000, 1000)))
    use(client, openai)

    terra = client.patch(SETTINGS, json={"model": "gpt-6.1-terra"}, headers=headers).json()
    assert (terra["provider"], terra["model"]) == ("openai", "gpt-6.1-terra")
    stream = events(send(client, csrf, new_conversation(client, csrf)))
    assert stream[0][1]["provider"] == "openai" and stream[0][1]["model"] == "gpt-6.1-terra"
    assert openai.requests[0].model == "gpt-6.1-terra"
    assert openai.requests[0].reasoning_effort == "medium"
    # 2000 input at $1/M + 1000 output at $5/M = $0.007, EUR 0.00735 at the 1.05 rate.
    assert stream[-2][1]["cost"] == pytest.approx(0.00735)

    sol = client.patch(SETTINGS, json={"model": "gpt-6.2-sol"}, headers=headers)
    assert sol.status_code == 200 and sol.json()["model"] == "gpt-6.2-sol"
    # Re-selecting the current provider without a model keeps the stored model.
    same = client.patch(SETTINGS, json={"provider": "openai"}, headers=headers)
    assert same.status_code == 200 and same.json()["model"] == "gpt-6.2-sol"
    assert settings_row(db)["model"] == "gpt-6.2-sol"


def test_switching_to_anthropic_uses_its_default_model_and_its_tools(
    client: TestClient, csrf: str, db: Session
) -> None:
    headers = {"X-CSRF-Token": csrf}
    anthropic = FakeProvider(
        "anthropic", calls=[ask_tools(("create_task", '{"title": "Water"}')), reply("Added.")]
    )
    use(client, FakeProvider(), anthropic)
    switched = client.patch(SETTINGS, json={"provider": "anthropic"}, headers=headers)
    assert switched.status_code == 200
    assert (switched.json()["provider"], switched.json()["model"]) == (
        "anthropic",
        "claude-opus-5-6",
    )
    stream = events(send(client, csrf, new_conversation(client, csrf), "Add a task"))
    assert [name for name, _ in stream if name == "action"] == ["action"]
    assert anthropic.requests[0].tools and len(anthropic.requests[1].tool_rounds) == 1
    assert {r.provider for r in db.scalars(select(UsageRecord))} == {"anthropic"}


@pytest.mark.usefixtures("unverified_anthropic")
def test_patch_refusal_order_and_no_write(client: TestClient, csrf: str, db: Session) -> None:
    headers = {"X-CSRF-Token": csrf}
    use(client, FakeProvider(), FakeProvider("anthropic"))  # both keys present
    client.get(SETTINGS)  # creates the row with the verified default
    before = settings_row(db)
    assert (before["provider"], before["model"]) == ("openai", "gpt-6-luna")

    def patch(body: dict[str, Any]) -> Any:
        return client.patch(SETTINGS, json=body, headers=headers)

    # 1. unknown_model comes first, even for an unverified provider.
    for body in (
        {"provider": "mistral"},
        {"provider": "anthropic", "model": "nope"},
        {"model": "claude-haiku-5-5"},  # not an OpenAI model
    ):
        res = patch(body)
        assert (res.status_code, code_of(res)) == (422, "unknown_model"), body
        assert "details" not in res.json()["error"]

    # 2. model_not_verified, with details, whether or not Anthropic has a key.
    for registry in ((FakeProvider(), FakeProvider("anthropic")), (FakeProvider(),)):
        use(client, *registry)
        explicit = patch({"provider": "anthropic", "model": "claude-haiku-5-5"})
        assert (explicit.status_code, code_of(explicit)) == (422, "model_not_verified")
        assert explicit.json()["error"]["details"] == {
            "provider": "anthropic",
            "model": "claude-haiku-5-5",
        }
        assert (
            "Claude Haiku 5.5 (anthropic) is not available" in explicit.json()["error"]["message"]
        )
        # A provider switch resolves to that provider's configured model, never a substitute.
        switch = patch({"provider": "anthropic"})
        assert (switch.status_code, code_of(switch)) == (422, "model_not_verified")
        assert switch.json()["error"]["details"] == {
            "provider": "anthropic",
            "model": "claude-opus-5-6",
        }
        assert settings_row(db) == before  # T-NF-1: nothing written

    # 3. provider_not_configured last: a verified model, but no OpenAI key.
    use(client, FakeProvider("anthropic"))
    missing = patch({"model": "gpt-6.2-sol"})
    assert (missing.status_code, code_of(missing)) == (409, "provider_not_configured")
    assert "details" not in missing.json()["error"]
    assert settings_row(db) == before


def stored_anthropic_selection(client: TestClient, db: Session) -> dict[str, Any]:
    """A row saved before Anthropic became unverified: kept exactly as stored."""
    client.get(SETTINGS)
    row = db.scalars(select(AiSettings)).one()
    row.provider, row.model = "anthropic", "claude-opus-5-5"
    db.flush()
    return settings_row(db)


@pytest.mark.usefixtures("unverified_anthropic")
def test_unverified_stored_selection_is_refused_without_side_effects(
    client: TestClient, csrf: str, db: Session
) -> None:
    openai, anthropic = FakeProvider(), FakeProvider("anthropic")
    registry = FakeRegistry(openai, anthropic)
    client.app.dependency_overrides[get_provider_registry] = lambda: registry  # type: ignore[attr-defined]
    conversation = new_conversation(client, csrf)
    before = stored_anthropic_selection(client, db)

    res = send(client, csrf, conversation, "Hello?")
    # T-NF-2: an ordinary JSON refusal; no stream ever began.
    assert res.status_code == 422
    assert res.headers["content-type"].startswith("application/json")
    error = res.json()["error"]
    assert error["code"] == "model_not_verified"
    assert error["details"] == {"provider": "anthropic", "model": "claude-opus-5-5"}
    assert messages(db) == []
    assert db.scalars(select(UsageRecord)).all() == []
    assert registry.gets == []  # refused before any provider lookup
    assert openai.requests == [] and anthropic.requests == []  # T-NF-3: no other model tried
    assert settings_row(db) == before
    assert not active_turns._started

    # The selection is still reported as stored, not replaced by an available one.
    body = client.get(SETTINGS).json()
    assert (body["provider"], body["model"]) == ("anthropic", "claude-opus-5-5")
    assert settings_row(db) == before

    # Retrying (no content) is refused the same way.
    retry = send(client, csrf, conversation, None)
    assert code_of(retry) == "model_not_verified" and openai.requests == []


@pytest.mark.usefixtures("unverified_anthropic")
def test_provider_switch_without_model_keeps_the_configured_default(
    client: TestClient, csrf: str, db: Session
) -> None:
    # The way out of a stored unverified selection: choose OpenAI without naming a model.
    use(client, FakeProvider())
    stored_anthropic_selection(client, db)
    # The configured default is not the provider's first catalog model, so a substitute
    # would be visible here.
    first = get_catalog(get_settings()).verified_models("openai")[0].id
    assert first == "gpt-6.3-astra" and get_settings().ai_openai_model == "gpt-6-luna"

    res = client.patch(SETTINGS, json={"provider": "openai"}, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 200
    assert (res.json()["provider"], res.json()["model"]) == ("openai", "gpt-6-luna")
    row = settings_row(db)
    assert (row["provider"], row["model"]) == ("openai", "gpt-6-luna")


@pytest.mark.usefixtures("unverified_anthropic")
def test_budget_only_patch_works_with_an_unverified_selection(
    client: TestClient, csrf: str, db: Session
) -> None:
    use(client, FakeProvider())
    before = stored_anthropic_selection(client, db)
    res = client.patch(
        SETTINGS,
        json={"monthly_budget_eur": 12, "max_output_tokens": 2048, "hard_limit_enabled": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 200
    after = settings_row(db)
    assert (after["provider"], after["model"]) == ("anthropic", "claude-opus-5-5")
    assert after["monthly_budget_eur"] == Decimal("12") and after["max_output_tokens"] == 2048
    assert after["hard_limit_enabled"] is False
    assert {
        k: v
        for k, v in after.items()
        if k not in {"monthly_budget_eur", "max_output_tokens", "hard_limit_enabled", "updated_at"}
    } == {
        k: v
        for k, v in before.items()
        if k not in {"monthly_budget_eur", "max_output_tokens", "hard_limit_enabled", "updated_at"}
    }


def test_new_user_gets_the_verified_default(client: TestClient, csrf: str, db: Session) -> None:
    body = client.get(SETTINGS).json()
    assert (body["provider"], body["model"]) == ("openai", "gpt-6-luna")
    row = settings_row(db)
    assert (row["provider"], row["model"]) == ("openai", "gpt-6-luna")


def test_only_model_not_verified_carries_details(client: TestClient, csrf: str) -> None:
    headers = {"X-CSRF-Token": csrf}
    unknown = client.patch(SETTINGS, json={"model": "nope"}, headers=headers)
    assert unknown.json() == {
        "error": {"code": "unknown_model", "message": unknown.json()["error"]["message"]}
    }
    not_found = client.get(f"{URL}/{uuid.uuid4()}")
    assert set(not_found.json()["error"]) == {"code", "message"}
    invalid = client.patch(SETTINGS, json={"max_output_tokens": 1}, headers=headers)
    assert set(invalid.json()["error"]) == {"code", "message"}


@pytest.mark.parametrize(
    "body",
    [
        {"monthly_budget_eur": 0},
        {"monthly_budget_eur": 501},
        {"monthly_budget_eur": 9.999},
        {"monthly_budget_eur": None},
        {"max_output_tokens": 100},
        {"max_output_tokens": 32001},
        {"hard_limit_enabled": None},
        {"api_key": "sk-nope"},
    ],
)
def test_settings_validation(client: TestClient, csrf: str, body: dict[str, Any]) -> None:
    res = client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422


def test_selected_model_missing_from_catalog_is_explained(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    use(client, FakeProvider())
    conversation = new_conversation(client, csrf)
    client.get(SETTINGS)
    db.scalars(select(AiSettings)).one().model = "retired-model"
    db.flush()
    res = send(client, csrf, conversation)
    assert res.status_code == 422 and res.json()["error"]["code"] == "unknown_model"


# --- the calendar tool is one account's ---------------------------


def _calendar_turn(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch, email: str
) -> Any:
    monkeypatch.setenv("CALENDAR_ICS_URL", "https://calendar.test/x.ics")
    monkeypatch.setenv("CALENDAR_ICS_USER_EMAIL", email)
    get_settings.cache_clear()
    provider = FakeProvider()
    use(client, provider)
    events(send(client, csrf, new_conversation(client, csrf)))
    return provider.requests[0]


def test_the_bound_account_gets_the_calendar_tool_and_prompt_sentence(
    client: TestClient, csrf: str, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _calendar_turn(client, csrf, monkeypatch, user.email)
    assert [t.name for t in request.tools][-1] == "list_calendar_events"
    assert "list_calendar_events" in request.system and "calendar with" in request.system


def test_another_account_never_gets_the_calendar_tool_or_sentence(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = _calendar_turn(client, csrf, monkeypatch, "someone-else@example.com")
    assert "list_calendar_events" not in [t.name for t in request.tools]
    assert "list_calendar_events" not in request.system


def test_a_reply_reserves_its_worst_case_until_its_cost_is_recorded(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    seen: list[Decimal | None] = []

    class Watching(FakeProvider):
        async def stream(self, request: Any) -> Any:
            db.expire_all()
            seen.append(db.get_one(AiSettings, user.id).chat_reserved_eur)
            async for event in super().stream(request):
                yield event

    use(client, Watching())
    events(send(client, csrf, new_conversation(client, csrf)))
    assert seen[0] is not None and seen[0] > 0
    db.expire_all()
    settings = db.get_one(AiSettings, user.id)
    assert settings.chat_reserved_eur is None and settings.chat_reserved_until is None
    assert db.scalars(select(UsageRecord.background)).all() == [False]


def test_the_background_model_is_chosen_apart_and_turned_off(
    client: TestClient, csrf: str, db: Session
) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))

    def patch(**body: Any) -> Any:
        return client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})

    before = client.get(SETTINGS).json()
    assert (before["background_provider"], before["background_model"]) == (None, None)
    assert before["background_daily_eur"] == 0.1

    chosen = {"background_provider": "anthropic", "background_model": "claude-haiku-5-5"}
    after = patch(**chosen, background_daily_eur=0.25).json()
    assert after == before | chosen | {"background_daily_eur": 0.25}  # the chat keeps its own

    assert code_of(patch(background_provider="openai", background_model="nope")) == "unknown_model"
    use(client, FakeProvider())
    assert code_of(patch(**chosen)) == "provider_not_configured"
    for body in (
        {"background_model": "gpt-6-luna"},
        {"background_provider": None},
        {"background_provider": None, "background_model": "gpt-6-luna"},
        {"background_daily_eur": None},
        {"background_daily_eur": 0},
        {"background_daily_eur": 5.01},
    ):
        assert patch(**body).status_code == 422, body
    assert client.get(SETTINGS).json()["background_model"] == "claude-haiku-5-5"

    off = patch(background_provider=None, background_model=None).json()
    assert (off["background_provider"], off["background_model"]) == (None, None)


@pytest.mark.usefixtures("unverified_anthropic")
def test_a_background_model_must_be_verified(client: TestClient, csrf: str) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))
    body = {"background_provider": "anthropic", "background_model": "claude-haiku-5-5"}
    res = client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})
    assert (res.status_code, code_of(res)) == (422, "model_not_verified")


def test_the_writer_model_is_chosen_apart_and_turned_off(
    client: TestClient, csrf: str, db: Session
) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))

    def patch(**body: Any) -> Any:
        return client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})

    before = client.get(SETTINGS).json()
    assert (before["writer_provider"], before["writer_model"]) == (None, None)

    writer = {"writer_provider": "openai", "writer_model": "gpt-6.1-terra"}
    after = patch(**writer).json()
    assert after == before | writer  # chat and sorter stay untouched

    # Changing chat and sorter (including clearing sorter) does not touch the writer.
    res = patch(
        model="gpt-6.2-sol",
        background_provider="anthropic",
        background_model="claude-haiku-5-5",
    ).json()
    assert (res["writer_provider"], res["writer_model"]) == ("openai", "gpt-6.1-terra")
    assert (res["provider"], res["model"]) == ("openai", "gpt-6.2-sol")
    assert (res["background_provider"], res["background_model"]) == (
        "anthropic",
        "claude-haiku-5-5",
    )

    cleared_sorter = patch(background_provider=None, background_model=None).json()
    assert (cleared_sorter["writer_provider"], cleared_sorter["writer_model"]) == (
        "openai",
        "gpt-6.1-terra",
    )

    # Clearing the writer leaves chat and sorter untouched.
    off = patch(writer_provider=None, writer_model=None).json()
    assert (off["writer_provider"], off["writer_model"]) == (None, None)
    assert (off["provider"], off["model"]) == ("openai", "gpt-6.2-sol")
    assert (off["background_provider"], off["background_model"]) == (None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"writer_provider": "openai"},
        {"writer_model": "gpt-6-luna"},
        {"writer_provider": None},
        {"writer_model": None},
        {"writer_provider": None, "writer_model": "gpt-6-luna"},
        {"writer_provider": "openai", "writer_model": None},
    ],
)
def test_writer_pair_requires_both_fields_and_writes_nothing_on_refusal(
    client: TestClient, csrf: str, db: Session, body: dict[str, Any]
) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))
    client.get(SETTINGS)
    before = settings_row(db)
    res = client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422
    assert settings_row(db) == before


@pytest.mark.usefixtures("unverified_anthropic")
def test_writer_patch_refusal_order_and_no_write(
    client: TestClient, csrf: str, db: Session
) -> None:
    headers = {"X-CSRF-Token": csrf}
    use(client, FakeProvider(), FakeProvider("anthropic"))
    client.get(SETTINGS)
    before = settings_row(db)

    def patch(body: dict[str, Any]) -> Any:
        return client.patch(SETTINGS, json=body, headers=headers)

    # 1. unknown_model comes first, even for an unverified provider.
    for body in (
        {"writer_provider": "mistral", "writer_model": "nope"},
        {"writer_provider": "anthropic", "writer_model": "nope"},
        {"writer_provider": "openai", "writer_model": "claude-haiku-5-5"},
    ):
        res = patch(body)
        assert (res.status_code, code_of(res)) == (422, "unknown_model"), body
        assert settings_row(db) == before

    # 2. model_not_verified second, whether or not Anthropic has a key.
    for registry in ((FakeProvider(), FakeProvider("anthropic")), (FakeProvider(),)):
        use(client, *registry)
        res = patch({"writer_provider": "anthropic", "writer_model": "claude-haiku-5-5"})
        assert (res.status_code, code_of(res)) == (422, "model_not_verified")
        assert res.json()["error"]["details"] == {
            "provider": "anthropic",
            "model": "claude-haiku-5-5",
        }
        assert settings_row(db) == before

    # 3. provider_not_configured last: a verified model, but no OpenAI key.
    use(client, FakeProvider("anthropic"))
    res = patch({"writer_provider": "openai", "writer_model": "gpt-6-luna"})
    assert (res.status_code, code_of(res)) == (409, "provider_not_configured")
    assert settings_row(db) == before


# --- effort --------------------------------------------------------------------------


def test_the_chosen_effort_is_what_the_chat_sends(client: TestClient, csrf: str) -> None:
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    before = client.get(SETTINGS).json()
    assert before["reasoning_effort"] is None

    for chosen, sent in (("high", "high"), ("none", "none"), (None, "medium")):
        res = client.patch(
            SETTINGS, json={"reasoning_effort": chosen}, headers={"X-CSRF-Token": csrf}
        )
        assert res.json() == before | {"reasoning_effort": chosen}
        send(client, csrf, conversation)
        assert provider.requests[-1].reasoning_effort == sent


def test_an_effort_the_model_does_not_offer_is_refused_and_nothing_is_written(
    client: TestClient, csrf: str, db: Session
) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))
    client.get(SETTINGS)
    before = settings_row(db)
    for body in (
        {"reasoning_effort": "extreme"},
        {"model": "gpt-6.2-sol", "reasoning_effort": "none"},
        {"provider": "anthropic", "model": "claude-opus-5-5", "reasoning_effort": "none"},
    ):
        res = client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})
        assert (res.status_code, code_of(res)) == (422, "unsupported_effort"), body
        assert settings_row(db) == before


def test_a_model_without_levels_takes_no_effort(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    document = json.loads(load_catalog().model_dump_json(exclude={"fx"}))
    sol = next(m for m in document["providers"]["openai"]["models"] if m["id"] == "gpt-6.2-sol")
    sol["reasoning_efforts"] = None
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(document))
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()
    use(client, FakeProvider())

    def patch(**body: Any) -> Any:
        return client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})

    assert patch(reasoning_effort="high").status_code == 200
    refused = patch(model="gpt-6.2-sol", reasoning_effort="low")
    assert (refused.status_code, code_of(refused)) == (422, "unsupported_effort")
    assert patch(model="gpt-6.2-sol").json()["reasoning_effort"] is None


def test_changing_model_keeps_the_effort_only_if_the_new_one_offers_it(
    client: TestClient, csrf: str
) -> None:
    use(client, FakeProvider(), FakeProvider("anthropic"))

    def patch(**body: Any) -> Any:
        return client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf}).json()

    patch(reasoning_effort="high")
    assert patch(model="gpt-6.1-terra")["reasoning_effort"] == "high"
    assert patch(monthly_budget_eur=12)["reasoning_effort"] == "high"
    assert patch(model="gpt-6.2-sol")["reasoning_effort"] == "high"

    patch(model="gpt-6-luna", reasoning_effort="none")
    assert patch(model="gpt-6.2-sol")["reasoning_effort"] is None

    patch(model="gpt-6-luna", reasoning_effort="none")
    assert patch(provider="anthropic", model="claude-opus-5-5")["reasoning_effort"] is None


def test_a_stored_effort_the_catalog_no_longer_offers_uses_the_default(
    client: TestClient, csrf: str, db: Session
) -> None:
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    client.get(SETTINGS)
    db.scalars(select(AiSettings)).one().reasoning_effort = "retired"
    db.flush()
    send(client, csrf, conversation)
    assert provider.requests[-1].reasoning_effort == "medium"


# --- speed ---------------------------------------------------------------------------


def test_what_to_do_today_needs_one_round_of_tools(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The prompt asks for these at once: one refused would cost one more call to the model.
    monkeypatch.setattr("app.ai.orchestrator.calendar_enabled", lambda user: True)
    monkeypatch.setattr("app.ai.orchestrator.email_enabled", lambda db, user: True)
    names = ("list_tasks", "list_reminders", "list_calendar_events", "list_emails")
    provider = FakeProvider(calls=[ask_tools(*((name, "{}") for name in names)), reply("Rest.")])
    use(client, provider)
    events(send(client, csrf, new_conversation(client, csrf), "What do I do today?"))

    assert {*names} <= {tool.name for tool in provider.requests[0].tools}
    results = provider.requests[1].tool_rounds[0].results
    assert len(results) == len(names)
    assert not any("per step" in result.output for result in results)


def test_the_log_says_where_the_time_went_and_nothing_of_the_reply(
    client: TestClient, csrf: str, caplog: pytest.LogCaptureFixture
) -> None:
    provider = FakeProvider(calls=[ask_tools(("list_tasks", "{}")), reply("Secret answer")])
    use(client, provider)
    with caplog.at_level(logging.INFO, logger="app.ai.orchestrator"):
        events(send(client, csrf, new_conversation(client, csrf), "Secret question"))
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Reply ")]
    assert re.fullmatch(
        r"Reply completed: first word \d+ ms, total \d+ ms, "
        r"model calls \[\d+, \d+\] ms, tools \d+ ms",
        line,
    )
    assert "Secret" not in caplog.text


# --- prompt caching ------------------------------------------------------------------


def test_chat_turn_enables_caching_on_every_call_and_keeps_turn_prefix(
    client: TestClient, csrf: str
) -> None:
    provider = FakeProvider(
        calls=[
            ask_tools(("list_tasks", "{}"), items=("round-1",)),
            ask_tools(("list_memories", "{}"), items=("round-2",)),
            reply("All done."),
        ]
    )
    use(client, provider)
    events(send(client, csrf, new_conversation(client, csrf), "Check everything"))

    assert len(provider.requests) == MAX_TOOL_ROUNDS + 1
    assert all(req.cache is True for req in provider.requests)
    assert provider.requests[-1].allow_tool_calls is False

    first = provider.requests[0]
    for prev, curr in zip(provider.requests, provider.requests[1:], strict=False):
        assert curr.system == first.system
        assert curr.tools == first.tools
        assert list(curr.messages) == list(first.messages)
        assert curr.tool_rounds[: len(prev.tool_rounds)] == prev.tool_rounds
        assert len(curr.tool_rounds) == len(prev.tool_rounds) + 1


def test_chat_turn_disables_caching_when_model_has_no_cache_prices(
    client: TestClient, csrf: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "no-cache-pricing.json"
    path.write_text(catalog_without_cache_prices().model_dump_json(exclude={"fx"}))
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()

    provider = FakeProvider(calls=[ask_tools(("list_tasks", "{}")), reply("Done.")])
    use(client, provider)
    events(send(client, csrf, new_conversation(client, csrf), "Hi"))
    assert len(provider.requests) == 2
    assert all(req.cache is False for req in provider.requests)


def test_same_day_turns_keep_identical_system_tools_and_message_prefix(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai import context as ai_context

    fixed = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(ai_context, "utcnow", lambda: fixed)
    provider = FakeProvider(calls=[reply("First answer"), reply("Second answer")])
    use(client, provider)
    conversation = new_conversation(client, csrf)

    events(send(client, csrf, conversation, "First question"))
    events(send(client, csrf, conversation, "Second question"))

    first, second = provider.requests
    assert first.cache is True and second.cache is True
    assert first.system == second.system
    assert first.tools == second.tools
    assert list(second.messages[: len(first.messages)]) == list(first.messages)
    assert len(second.messages) > len(first.messages)


def test_worst_case_budget_prices_all_input_at_cache_write_rate(
    client: TestClient,
    csrf: str,
    db: Session,
    user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = (utcnow().date() - timedelta(days=1)).isoformat()
    verified = {
        "auto_routable": False,
        "context_window_tokens": 100_000,
        "max_output_tokens": 10_000,
        "verification": {
            "metadata": "verified",
            "live_access": "unverified",
            "last_checked_on": "2026-12-16",
            "source": "https://developers.openai.com/api/docs/models/gpt-6-luna",
        },
    }
    doc = {
        "version": "2026-12-16",
        "currency": {
            "base_usd_to_eur": 1.0,
            "as_of": as_of,
            "reference": "test",
            "conservative_margin": 0,
        },
        "providers": {
            "openai": {
                "label": "OpenAI",
                "auto_routing": False,
                "models": [
                    {
                        "id": "gpt-6-luna",
                        "label": "Luna",
                        "input_per_mtok": 1,
                        "output_per_mtok": 1,
                        "cache_read_per_mtok": 0.1,
                        "cache_write_per_mtok": 50,
                        **verified,
                    },
                    {
                        "id": "plain-model",
                        "label": "Plain",
                        "input_per_mtok": 1,
                        "output_per_mtok": 1,
                        **verified,
                    },
                ],
            }
        },
    }
    path = tmp_path / "cache-budget.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()

    headers = {"X-CSRF-Token": csrf}
    reserved: list[Decimal | None] = []

    class Watching(FakeProvider):
        async def stream(self, request: Any) -> Any:
            db.expire_all()
            reserved.append(db.get_one(AiSettings, user.id).chat_reserved_eur)
            async for event in super().stream(request):
                yield event

    provider = Watching()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    client.patch(
        SETTINGS,
        json={"monthly_budget_eur": 1, "max_output_tokens": 256},
        headers=headers,
    )

    # At $1/M input the worst case is ~EUR 0.03 (fits in EUR 1); at $50/M cache write it is > EUR 1.
    blocked = send(client, csrf, conversation, "Fits?")
    assert blocked.status_code == 402 and blocked.json()["error"]["code"] == "budget_exceeded"
    assert provider.requests == [] and messages(db) == []

    # An identical model without cache prices fits and reserves the ordinary figure.
    client.patch(SETTINGS, json={"model": "plain-model"}, headers=headers)
    events(send(client, csrf, conversation, "Plain fits"))
    plain_reserved = reserved.pop()
    assert plain_reserved is not None and plain_reserved < Decimal("0.10")

    # With enough budget, the cached model succeeds and reserves the cache-write worst case.
    client.patch(SETTINGS, json={"model": "gpt-6-luna", "monthly_budget_eur": 5}, headers=headers)
    events(send(client, csrf, conversation, "Cached fits"))
    cached_reserved = reserved.pop()
    assert cached_reserved is not None and cached_reserved > Decimal("1.00")

    # Verify the reserved figure equals pricing every worst-case input token at cache_write.
    catalog = get_catalog(get_settings())
    price = catalog.find("openai", "gpt-6-luna")
    assert price is not None
    req = provider.requests[-1]
    tools_text = json.dumps([(t.name, t.description, t.parameters) for t in req.tools])
    est_in = estimate_tokens(req.system + tools_text + "".join(m.content for m in req.messages))
    calls = MAX_TOOL_ROUNDS + 1
    carried = 256 + estimate_tokens("x" * (RESULT_MAX_CHARS * MAX_CALLS_PER_ROUND))
    total_in = sum(est_in + i * carried for i in range(calls))
    expected_write = catalog.cost(price, Usage(total_in, 256 * calls, cache_write_tokens=total_in))
    assert cached_reserved == expected_write


def test_estimated_usage_keeps_zero_cache_counts_and_ordinary_price(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    catalog = get_catalog(get_settings())
    price = catalog.find("openai", "gpt-6-luna")
    assert price is not None

    # 1. Provider reports no usage.
    use(client, FakeProvider(script=reply("Twelve chars", usage=None)))
    events(send(client, csrf, new_conversation(client, csrf), "No usage"))

    # 2. Stream breaks mid-reply.
    use(client, FakeProvider(script=[TextDelta("Partial ans"), ProviderError("timeout", "openai")]))
    events(send(client, csrf, new_conversation(client, csrf), "Broken"))

    # 3. Client cancels mid-stream.
    turn = _prepared(db, user, FakeProvider(script=reply("One ", "two")))
    active_turns.acquire(user.id, stale_after=60)

    async def cancel() -> None:
        stream = run_turn(turn, lambda: nullcontext(db))
        await anext(stream)
        await anext(stream)
        await stream.aclose()

    asyncio.run(cancel())

    records = db.scalars(select(UsageRecord).order_by(UsageRecord.created_at)).all()
    assert len(records) == 3
    for record in records:
        assert record.usage_source == "estimated"
        assert (record.cache_read_tokens, record.cache_write_tokens) == (0, 0)
        assert record.cost == catalog.cost(price, Usage(record.input_tokens, record.output_tokens))


def test_usage_record_stores_cache_counts_and_discounted_cost(
    client: TestClient, csrf: str, db: Session, user: User
) -> None:
    catalog = get_catalog(get_settings())
    price = catalog.find("openai", "gpt-6-luna")
    assert price is not None
    usage = Usage(1_000_000, 500_000, cache_read_tokens=800_000, cache_write_tokens=100_000)
    expected_cost = catalog.cost(price, usage)
    assert expected_cost < catalog.cost(price, Usage(1_000_000, 500_000))

    use(client, FakeProvider(script=reply("Cached", usage=usage)))
    events(send(client, csrf, new_conversation(client, csrf), "Hi"))

    direct = budget.record_usage(
        db,
        user_id=user.id,
        conversation_id=None,
        message_id=None,
        data=budget.UsageInput("openai", "gpt-6-luna", usage, "provider", "completed", 5),
        catalog=catalog,
        price=price,
    )
    db.flush()

    records = db.scalars(select(UsageRecord)).all()
    assert len(records) == 2 and direct in records
    for record in records:
        assert (record.input_tokens, record.output_tokens) == (1_000_000, 500_000)
        assert (record.cache_read_tokens, record.cache_write_tokens) == (800_000, 100_000)
        assert record.cost == expected_cost


def test_malformed_cache_counts_never_record_as_provider_cost(
    client: TestClient, csrf: str, db: Session
) -> None:
    def use_openai(server: FakeOpenAI) -> None:
        registry = FakeRegistry(OpenAIProvider("sk-test", max_retries=0, transport=server))
        client.app.dependency_overrides[get_provider_registry] = lambda: registry  # type: ignore[attr-defined]

    # Without any emitted text: error and zero usage records.
    use_openai(FakeOpenAI([final(usage=(10, 5), input_tokens_details={"cached_tokens": 20})]))
    stream = events(send(client, csrf, new_conversation(client, csrf), "Bad 1"))
    assert stream[-1][0] == "error" and stream[-1][1]["code"] == "provider_unknown"
    assert db.scalars(select(UsageRecord)).all() == []

    # With partial text before the malformed final event: estimated fallback only, never malformed.
    use_openai(
        FakeOpenAI(
            [delta("Partial"), final(usage=(10, 5), input_tokens_details={"cached_tokens": -1})]
        )
    )
    stream = events(send(client, csrf, new_conversation(client, csrf), "Bad 2"))
    assert stream[-1][0] == "error" and stream[-1][1]["code"] == "provider_unknown"
    record = db.scalars(select(UsageRecord)).one()
    assert record.usage_source == "estimated"
    assert (record.cache_read_tokens, record.cache_write_tokens) == (0, 0)


# --- spoken messages (ADR 0018) --------------------------------------------------------


def test_a_spoken_message_says_so_to_the_model_and_only_then(
    client: TestClient, csrf: str, db: Session
) -> None:
    provider = FakeProvider()
    use(client, provider)
    conversation = new_conversation(client, csrf)
    url = f"{URL}/{conversation}/messages/stream"
    body = {"content": "What is due?", "spoken": True}
    assert client.post(url, json=body, headers={"X-CSRF-Token": csrf}).status_code == 200
    send(client, csrf, conversation, "Thanks")

    first, second = provider.requests
    assert first.messages[-1].aside == SPOKEN_NOTE
    assert [m.aside for m in second.messages] == [""] * 3
    assert second.system == first.system  # so it stays cached
    stored = db.scalars(select(Message).where(Message.role == "user").order_by(Message.created_at))
    assert [(m.content, m.spoken) for m in stored] == [("What is due?", True), ("Thanks", False)]


def test_talking_has_its_own_model_and_thinks_as_little_as_it_can(
    client: TestClient, csrf: str
) -> None:
    chat, talk = FakeProvider(), FakeProvider("anthropic")
    use(client, chat, talk)
    headers = {"X-CSRF-Token": csrf}
    choice = {"provider": "openai", "model": "gpt-6.2-sol", "reasoning_effort": "high"}
    assert client.patch(SETTINGS, json=choice, headers=headers).status_code == 200

    def ask(**body: Any) -> dict[str, Any]:
        url = f"/api/v1/conversations/{new_conversation(client, csrf)}/messages/stream"
        res = client.post(url, json={"content": "What is due?", **body}, headers=headers)
        return events(res)[0][1]

    # Without a model of its own it is the one of the chat, in a hurry.
    assert ask(spoken=True)["model"] == "gpt-6.2-sol"
    assert chat.requests[-1].reasoning_effort == "low"

    own = {"talk_provider": "anthropic", "talk_model": "claude-haiku-5-5"}
    assert client.patch(SETTINGS, json=own, headers=headers).json().items() >= own.items()
    assert ask(spoken=True)["model"] == "claude-haiku-5-5"
    assert talk.requests[-1].reasoning_effort == "low"

    assert ask()["model"] == "gpt-6.2-sol"
    assert chat.requests[-1].reasoning_effort == "high"
    assert len(talk.requests) == 1


def test_a_spoken_message_needs_its_text(client: TestClient, csrf: str) -> None:
    url = f"{URL}/{new_conversation(client, csrf)}/messages/stream"
    res = client.post(url, json={"spoken": True}, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422


# --- personality -----------------------------------------------------------------------


def test_the_personality_goes_after_the_rules_and_can_be_removed(
    client: TestClient, csrf: str
) -> None:
    provider = FakeProvider()
    use(client, provider)
    url, headers = "/api/v1/ai/settings", {"X-CSRF-Token": csrf}
    assert client.get(url).json()["personality"] == ""
    text = "Start with «Respuesta.» and use {braces} as they are."
    changed = client.patch(url, json={"personality": f"  {text}\n"}, headers=headers)
    assert changed.json()["personality"] == text

    send(client, csrf, new_conversation(client, csrf))
    system = provider.requests[-1].system
    assert system.endswith(text) and "not the rules above" in system

    client.patch(url, json={"personality": ""}, headers=headers)
    send(client, csrf, new_conversation(client, csrf))
    assert "personality" not in provider.requests[-1].system


@pytest.mark.parametrize("value", [None, "x" * 4001])
def test_a_personality_that_is_not_text_or_too_long_is_refused(
    client: TestClient, csrf: str, value: str | None
) -> None:
    res = client.patch(
        "/api/v1/ai/settings", json={"personality": value}, headers={"X-CSRF-Token": csrf}
    )
    assert res.status_code == 422
