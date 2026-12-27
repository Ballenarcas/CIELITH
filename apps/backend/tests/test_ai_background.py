"""Model calls without the owner present: what they send and what they may spend."""

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai import budget
from app.ai.background import BackgroundModel
from app.ai.errors import (
    BackgroundOffError,
    BudgetExceededError,
    ModelNotVerifiedError,
    ProviderNotConfiguredError,
    UnknownModelError,
)
from app.ai.models import AiSettings, UsageRecord
from app.ai.pricing import estimate_tokens
from app.ai.providers.base import Completed, ProviderError, TextDelta, Usage
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.api.deps import get_catalog
from app.core.config import get_settings
from app.core.time import utcnow
from app.modules.users.models import User
from tests.ai_fakes import (
    FakeProvider,
    FakeRegistry,
    ask_tools,
    catalog_with_unverified_anthropic,
    reply,
)

# (3 input + 100 output tokens at the prices of claude-haiku-5-5) x 1.05
WORST_CASE = Decimal("0.000053")


@pytest.fixture
def settings(db: Session, user: User) -> AiSettings:
    row = get_ai_settings(db, user, get_settings(), get_catalog(get_settings()))
    row.background_provider, row.background_model = "anthropic", "claude-haiku-5-5"
    db.commit()
    return row


@pytest.fixture
def opened() -> Iterator[list[BackgroundModel]]:
    models: list[BackgroundModel] = []
    yield models
    for model in models:
        model.close()


def ask(
    db: Session,
    user: User,
    opened: list[BackgroundModel],
    script: list[Any] | None = None,
    **changes: Any,
) -> tuple[str | None, FakeProvider]:
    provider = changes.pop("provider", None) or FakeProvider("anthropic", script)
    values: dict[str, Any] = {
        "config": get_settings(),
        "registry": cast(ProviderRegistry, FakeRegistry(provider)),
        "load_catalog": lambda: get_catalog(get_settings()),
    }
    model = BackgroundModel(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False), **(values | changes)
    )
    opened.append(model)
    db.commit()
    try:
        answer = model.complete(user.id, system="Sort", text="Hello", max_output_tokens=100)
        return answer, provider
    finally:
        db.expire_all()


def records(db: Session) -> list[tuple[str, str, int, int]]:
    rows = db.scalars(select(UsageRecord).where(UsageRecord.background))
    return [(r.status, r.usage_source, r.input_tokens, r.output_tokens) for r in rows]


def test_sends_only_the_text_and_records_the_real_cost(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    answer, provider = ask(db, user, opened, reply("Hi ", "there", usage=Usage(20, 5)))
    assert answer == "Hi there"
    (request,) = provider.requests
    assert request.model == "claude-haiku-5-5"  # not the one of the chat
    assert (request.system, [m.content for m in request.messages]) == ("Sort", ["Hello"])
    assert request.tools == () and request.max_output_tokens == 100
    assert records(db) == [("completed", "provider", 20, 5)]
    assert budget.month_spent(db, user) == Decimal("0.000005")


def test_the_worst_case_is_already_spent_while_the_model_answers(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    seen: list[Decimal] = []

    class Watching(FakeProvider):
        async def stream(self, request: Any) -> Any:
            with sessionmaker(bind=db.get_bind())() as other:
                seen.append(budget.month_spent(other, user))
            async for event in super().stream(request):
                yield event

    ask(db, user, opened, provider=Watching("anthropic", reply("x", usage=Usage(1, 1))))
    assert seen == [WORST_CASE]
    assert budget.month_spent(db, user) < WORST_CASE


def test_a_process_that_dies_leaves_the_worst_case_recorded(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    class Dies(FakeProvider):
        async def stream(self, request: Any) -> Any:
            yield TextDelta("x")
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        ask(db, user, opened, provider=Dies("anthropic"))
    assert records(db) == [("interrupted", "estimated", 3, 100)]


def test_the_daily_limit_holds_even_without_the_monthly_one(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    settings.hard_limit_enabled = False
    ask(db, user, opened)
    record = db.scalars(select(UsageRecord)).one()
    record.cost = Decimal("0.10") - WORST_CASE
    ask(db, user, opened, reply("x", usage=Usage(0, 0)))  # exactly the limit
    record.cost += Decimal("0.000001")
    with pytest.raises(BudgetExceededError, match="daily limit"):
        ask(db, user, opened)
    assert len(records(db)) == 2  # the refused one is not recorded
    record.created_at = utcnow() - timedelta(days=1)
    ask(db, user, opened)  # another day


def test_the_chat_does_not_use_up_the_daily_limit(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    ask(db, user, opened)
    record = db.scalars(select(UsageRecord)).one()
    record.background, record.cost = False, Decimal("5")
    ask(db, user, opened)
    record.cost = Decimal("10")
    with pytest.raises(BudgetExceededError, match="monthly"):
        ask(db, user, opened)


def test_what_a_reply_in_progress_may_cost_is_not_available(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    budget.reserve_chat(settings, Decimal("10"), timedelta(minutes=5))
    with pytest.raises(BudgetExceededError, match="monthly"):
        ask(db, user, opened)
    settings.chat_reserved_until = utcnow() - timedelta(seconds=1)  # a reply that was lost
    ask(db, user, opened)


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ([ProviderError("rate_limit", "anthropic")], []),
        ([ProviderError("unavailable", "anthropic")], []),
        # It may have been billed.
        ([ProviderError("timeout", "anthropic")], [("error", "estimated", 3, 100)]),
        (
            [TextDelta("x" * 30), ProviderError("unavailable", "anthropic")],
            [("error", "estimated", 3, 10)],
        ),
        # What it thought was billed too, and nobody saw it.
        (
            [TextDelta("x" * 30), ProviderError("timeout", "anthropic")],
            [("error", "estimated", 3, 100)],
        ),
    ],
)
def test_a_failure_costs_only_what_it_may_have_used(
    db: Session,
    user: User,
    settings: AiSettings,
    opened: list[BackgroundModel],
    script: list[Any],
    expected: list[Any],
) -> None:
    with pytest.raises(ProviderError):
        ask(db, user, opened, script)
    assert records(db) == expected


def test_an_answer_that_takes_too_long_is_cut(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    class Slow(FakeProvider):
        async def stream(self, request: Any) -> Any:
            while True:  # it never stops sending, so no read ever times out
                await asyncio.sleep(0.01)
                yield TextDelta("")

    config = get_settings().model_copy(update={"ai_request_timeout_seconds": 0.1})
    with pytest.raises(ProviderError) as error:
        ask(db, user, opened, provider=Slow("anthropic"), config=config)
    assert error.value.kind == "timeout"
    assert records(db) == [("error", "estimated", 3, 100)]


@pytest.mark.parametrize(
    ("script", "status"),
    [
        (reply("Half an ans", stop="max_tokens"), "truncated"),
        (reply("", stop="refusal"), "error"),
        (ask_tools(("delete_task", "{}")), "error"),  # it was offered none
    ],
)
def test_an_answer_that_is_not_whole_is_not_returned(
    db: Session,
    user: User,
    settings: AiSettings,
    opened: list[BackgroundModel],
    script: list[Any],
    status: str,
) -> None:
    answer, _ = ask(db, user, opened, script)
    assert answer is None
    assert records(db) == [(status, "provider", 1000, 500)]


def test_an_answer_without_usage_keeps_the_worst_case(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    ask(db, user, opened, [TextDelta("x"), Completed("end", None)])
    assert records(db) == [("completed", "estimated", 3, 100)]


def test_nothing_runs_until_a_usable_model_is_chosen(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    provider = FakeProvider("anthropic")
    unverified = catalog_with_unverified_anthropic()
    with pytest.raises(ModelNotVerifiedError):
        ask(db, user, opened, provider=provider, load_catalog=lambda: unverified)
    with pytest.raises(ProviderNotConfiguredError):
        ask(db, user, opened, registry=FakeRegistry())
    settings.background_model = "gone"
    with pytest.raises(UnknownModelError):
        ask(db, user, opened, provider=provider)
    settings.background_provider = settings.background_model = None
    with pytest.raises(BackgroundOffError):
        ask(db, user, opened, provider=provider)
    assert provider.requests == [] and records(db) == []


def test_several_calls_share_one_event_loop(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    loops = set()

    class Remembers(FakeProvider):
        async def stream(self, request: Any) -> Any:
            loops.add(asyncio.get_running_loop())
            async for event in super().stream(request):
                yield event

    ask(db, user, opened, provider=Remembers("anthropic"))
    opened[0].complete(user.id, system="Sort", text="Again", max_output_tokens=100)
    assert len(loops) == 1


def test_both_entry_points_disable_caching_and_store_reported_cache_counts(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    catalog = get_catalog(get_settings())
    haiku = catalog.find("anthropic", "claude-haiku-5-5")
    assert haiku is not None
    usage = Usage(1_000_000, 200_000, cache_read_tokens=800_000, cache_write_tokens=100_000)
    expected_cost = catalog.cost(haiku, usage)
    assert expected_cost < catalog.cost(haiku, Usage(1_000_000, 200_000))

    provider = FakeProvider("anthropic", reply("ok", usage=usage))
    model = BackgroundModel(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False),
        config=get_settings(),
        registry=cast(ProviderRegistry, FakeRegistry(provider)),
        load_catalog=lambda: catalog,
    )
    opened.append(model)
    db.commit()

    assert model.complete(user.id, system="Sort", text="Mail", max_output_tokens=100) == "ok"
    assert (
        asyncio.run(
            model.complete_for_owner(user.id, system="Draft", text="Reply", max_output_tokens=100)
        )
        == "ok"
    )
    db.expire_all()

    assert len(provider.requests) == 2
    assert all(req.cache is False for req in provider.requests)
    rows = db.scalars(select(UsageRecord).order_by(UsageRecord.created_at)).all()
    assert [r.background for r in rows] == [True, False]
    for row in rows:
        assert (row.input_tokens, row.output_tokens) == (1_000_000, 200_000)
        assert (row.cache_read_tokens, row.cache_write_tokens) == (800_000, 100_000)
        assert row.cost == expected_cost


def test_background_worst_case_ignores_cache_write_price(
    db: Session, user: User, settings: AiSettings, opened: list[BackgroundModel]
) -> None:
    catalog = get_catalog(get_settings())
    haiku = catalog.find("anthropic", "claude-haiku-5-5")
    assert haiku is not None
    large_text = "a" * 30_000
    est_in = estimate_tokens("Sort" + large_text)
    ordinary_worst = catalog.cost(haiku, Usage(est_in, 100))
    write_worst = catalog.cost(haiku, Usage(est_in, 100, cache_write_tokens=est_in))
    assert ordinary_worst != write_worst

    seen: list[Decimal] = []

    class Watching(FakeProvider):
        async def stream(self, request: Any) -> Any:
            with sessionmaker(bind=db.get_bind())() as other:
                seen.append(budget.month_spent(other, user))
            async for event in super().stream(request):
                yield event

    provider = Watching("anthropic", [TextDelta("x"), Completed("end", None)])
    model = BackgroundModel(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False),
        config=get_settings(),
        registry=cast(ProviderRegistry, FakeRegistry(provider)),
        load_catalog=lambda: catalog,
    )
    opened.append(model)
    db.commit()
    model.complete(user.id, system="Sort", text=large_text, max_output_tokens=100)
    db.expire_all()

    assert seen == [ordinary_worst]
    record = db.scalars(select(UsageRecord)).one()
    assert record.cost == ordinary_worst
    assert (record.cache_read_tokens, record.cache_write_tokens) == (0, 0)
