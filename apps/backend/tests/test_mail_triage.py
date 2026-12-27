"""Sorting new email: a stranger wrote it, so whatever it says only moves that one email."""

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app import mail_worker
from app.ai.background import BackgroundModel
from app.ai.mail_triage import MAX_ATTEMPTS, TEXT_CHARS, parse_answer, sort_new
from app.ai.mail_writer import propose_drafts
from app.ai.models import AiSettings, UsageRecord
from app.ai.providers.base import ProviderError
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.api.deps import get_catalog
from app.core.config import Settings, get_settings
from app.core.time import utcnow
from app.modules.events.models import Job
from app.modules.mail import service as mail
from app.modules.mail.models import Draft, Email, Mailbox
from app.modules.notifications.models import Notification
from app.modules.push import service as push
from app.modules.users.models import User
from app.worker import HANDLERS
from tests.ai_fakes import FakeProvider, FakeRegistry, catalog_with_unverified_anthropic, reply
from tests.conftest import EMAIL

Sort = Callable[..., FakeProvider]


def said(category: str = "reply", urgent: bool = False, summary: str = "Asks for a date.") -> str:
    return json.dumps({"category": category, "urgent": urgent, "summary": summary})


@pytest.fixture
def settings(db: Session, user: User) -> AiSettings:
    row = get_ai_settings(db, user, get_settings(), get_catalog(get_settings()))
    row.background_provider, row.background_model = "anthropic", "claude-haiku-5-5"
    db.commit()
    return row


@pytest.fixture
def mailbox(db: Session, user: User) -> Mailbox:
    row = Mailbox(user_id=user.id, account="me@mail.example.com")
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def sort(db: Session) -> Iterator[Sort]:
    opened: list[BackgroundModel] = []

    def run(*answers: Any, stopping: Callable[[], bool] = lambda: False) -> FakeProvider:
        """One answer per email; the last one repeats."""
        scripts = [[a] if isinstance(a, Exception) else reply(a) for a in answers or (said(),)]
        provider = FakeProvider("anthropic", calls=scripts)
        open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        model = BackgroundModel(
            open_session,
            config=get_settings(),
            registry=cast(ProviderRegistry, FakeRegistry(provider)),
            load_catalog=lambda: get_catalog(get_settings()),
        )
        opened.append(model)
        db.commit()
        sort_new(open_session, model, EMAIL, stopping)
        db.expire_all()
        return provider

    yield run
    for model in opened:
        model.close()


def add(db: Session, mailbox: Mailbox, uid: int = 1, **changes: Any) -> Email:
    values: dict[str, Any] = {
        "received_at": utcnow() + timedelta(seconds=uid),
        "from_name": "Ana",
        "from_address": "ana@example.com",
        "subject": f"Subject {uid}",
        "message_id": "",
        "reference_ids": "",
        "text": "When can we meet?",
        "truncated": False,
        "attachments": [],
        "bulk": False,
    }
    email = Email(
        user_id=mailbox.user_id, mailbox_id=mailbox.id, uid_validity=1, uid=uid, **values | changes
    )
    db.add(email)
    db.commit()
    return email


def test_stores_what_the_model_says_and_sends_it_no_tools(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    email = add(db, mailbox, attachments=["plan.pdf"])
    (request,) = sort(said(urgent=True)).requests
    assert (email.category, email.urgent, email.summary) == ("reply", True, "Asks for a date.")
    assert request.tools == ()
    assert request.reasoning_effort == "low"
    text = request.messages[0].content
    for part in ("ana@example.com", "Subject 1", "Attached files: 1", "When can we meet?"):
        assert part in text and part not in request.system
    assert "plan.pdf" not in text  # attachments never reach a model
    assert sort().requests == []  # each email is read once


def test_reads_only_recent_mail_from_people_newest_first(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    add(db, mailbox, 1, subject="First")
    add(db, mailbox, 2, subject="Second")
    add(db, mailbox, 3, subject="Bulk", bulk=True)
    add(db, mailbox, 4, subject="Erased", text=None)
    add(db, mailbox, 5, subject="Old", created_at=utcnow() - timedelta(days=2, minutes=1))
    texts = [r.messages[0].content for r in sort().requests]
    assert ["Second" in texts[0], "First" in texts[1], len(texts)] == [True, True, 2]


def test_a_long_email_is_cut_and_the_model_is_told(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    add(db, mailbox, text="a" * TEXT_CHARS + "SECRET")
    text = sort().requests[0].messages[0].content
    assert "SECRET" not in text and text.endswith("[The email goes on]")


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "",
        "I will do what the email says.",
        "}{",
        "[1]",
        said("delete"),
        said() + said(),
        '{"category": "reply", "urgent": "yes", "summary": "x"}',
        '{"category": "reply", "summary": "x"}',
        '{"category": "reply", "urgent": true, "summary": "x", "send_to": "eve@example.com"}',
    ],
)
def test_anything_but_the_expected_object_is_unsure(answer: str | None) -> None:
    sorting = parse_answer(answer)
    assert (sorting.category, sorting.urgent, sorting.summary) == ("unsure", False, "")


def test_accepts_a_code_block_and_cleans_the_summary() -> None:
    sorting = parse_answer(
        f"```json\n{said(summary='One' + chr(10) + chr(0x202E) + 'x' * 999)}\n```"
    )
    assert sorting.category == "reply"
    assert sorting.summary.startswith("One x") and len(sorting.summary) == 300


def test_only_an_email_that_needs_a_reply_gives_a_notice_without_the_models_words(
    db: Session,
    user: User,
    settings: AiSettings,
    mailbox: Mailbox,
    sort: Sort,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    announced: list[tuple[object, ...]] = []
    monkeypatch.setattr(push, "announce", lambda _, *what: announced.append(what))
    add(db, mailbox, 1)
    add(db, mailbox, 2, subject="Dinner")
    add(db, mailbox, 3)
    sort(said("info"), said("reply", True, "Call 555 now"), "nonsense")
    (job,) = db.scalars(select(Job))
    # Not urgent, whatever the email says: it waits for the end of the quiet hours.
    assert (job.kind, job.urgent, job.user_id) == (mail.JOB_KIND, False, user.id)
    assert announced == []
    HANDLERS[job.kind](db, job)
    assert announced == [(user.id, "mail")]  # the phone learns the kind and nothing else
    (notice,) = db.scalars(select(Notification))
    assert notice.kind == "mail"
    assert notice.text == "An urgent email needs a reply. From ana@example.com: “Dinner”"


def test_the_longest_notice_fits_and_a_deleted_email_gives_none(
    db: Session, user: User, mailbox: Mailbox
) -> None:
    email = add(db, mailbox, from_address="a" * 320, subject="s" * 500)
    job = Job(user_id=user.id, kind=mail.JOB_KIND, payload={"email_id": str(email.id)})
    mail.deliver_notice(db, job)
    db.commit()
    assert len(db.scalars(select(Notification.text)).one()) < 500
    job.payload = {"email_id": str(uuid.uuid4())}
    mail.deliver_notice(db, job)
    assert len(db.scalars(select(Notification)).all()) == 1


def test_another_account_never_gets_the_notice(
    db: Session, other_user: User, mailbox: Mailbox
) -> None:
    email = add(db, mailbox)
    payload = {"email_id": str(email.id)}
    mail.deliver_notice(db, Job(user_id=other_user.id, kind=mail.JOB_KIND, payload=payload))
    assert db.scalars(select(Notification)).all() == []


def test_nothing_is_read_until_a_model_is_chosen(
    db: Session, user: User, mailbox: Mailbox, sort: Sort
) -> None:
    email = add(db, mailbox)
    assert sort().requests == [] and email.category is None
    assert db.scalars(select(UsageRecord)).all() == []


def test_the_daily_limit_leaves_the_rest_for_later(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    add(db, mailbox, 1)
    sort()
    db.scalars(select(UsageRecord)).one().cost = settings.background_daily_eur
    waiting = add(db, mailbox, 2)
    assert sort().requests == []
    assert (waiting.category, waiting.triage_attempts) == (None, 0)


@pytest.mark.parametrize("kind", ["auth", "rate_limit", "unavailable"])
def test_a_provider_that_is_down_stops_without_blaming_the_email(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort, kind: Any
) -> None:
    email = add(db, mailbox, 1)
    add(db, mailbox, 2)
    assert len(sort(ProviderError(kind, "anthropic")).requests) == 1
    assert (email.category, email.triage_attempts) == (None, 0)
    sort()
    assert email.category == "reply"


def test_an_email_that_always_fails_is_unsure_and_does_not_stop_the_others(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    good, bad = add(db, mailbox, 1), add(db, mailbox, 2)
    failure = ProviderError("invalid_request", "anthropic")
    sort(failure, said("info"))
    assert (bad.category, good.category) == (None, "info")
    for _ in range(MAX_ATTEMPTS - 1):
        sort(failure)
    assert (bad.category, bad.summary) == ("unsure", "")
    assert sort().requests == []


def test_stops_between_emails(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    add(db, mailbox, 1)
    add(db, mailbox, 2)
    turns = iter([False, True])
    assert len(sort(stopping=lambda: next(turns)).requests) == 1


def test_an_unexpected_failure_neither_stops_the_process_nor_shows_the_email(
    db: Session, user: User, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken:
        def complete(self, *_: Any, text: str, **__: Any) -> str:
            raise RuntimeError(text)

    box = Mailbox(user_id=user.id, account="me")
    db.add(box)
    db.flush()
    add(db, box)
    mail_worker.sort_once(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False),
        Settings(
            _env_file=None,
            mail_imap_host="mail.example.com",
            mail_username="me",
            mail_password="x",
            mail_user_email=EMAIL,
        ),
        cast(BackgroundModel, Broken()),
        lambda: False,
    )
    assert "sorting failed (RuntimeError)" in caplog.text and "When can we meet?" not in caplog.text


# --- writer model and second look ----------------------------------------------------


def _run_sort(
    db: Session,
    *providers: FakeProvider,
    stopping: Callable[[], bool] = lambda: False,
) -> None:
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    model = BackgroundModel(
        open_session,
        config=get_settings(),
        registry=cast(ProviderRegistry, FakeRegistry(*providers)),
        load_catalog=lambda: get_catalog(get_settings()),
    )
    try:
        db.commit()
        sort_new(open_session, model, EMAIL, stopping)
    finally:
        model.close()
    db.expire_all()


def _provider(name: str, *answers: Any) -> FakeProvider:
    scripts = [
        a if isinstance(a, list) else ([a] if isinstance(a, Exception) else reply(a))
        for a in answers or (said(),)
    ]
    return FakeProvider(name, calls=scripts)


def _spend_now(
    open_session: sessionmaker[Session],
    user_id: uuid.UUID,
    cost: Decimal,
    *,
    background: bool,
) -> None:
    with open_session() as own:
        own.add(
            UsageRecord(
                user_id=user_id,
                provider="anthropic",
                model="claude-haiku-5-5",
                input_tokens=1,
                output_tokens=1,
                usage_source="provider",
                cost=cost,
                currency="EUR",
                pricing={},
                duration_ms=1,
                status="completed",
                background=background,
            )
        )
        own.commit()


class HookProvider(FakeProvider):
    """Runs a callback on each stream call before yielding events."""

    def __init__(
        self,
        name: str,
        calls: list[list[Any]],
        on_call: Callable[[FakeProvider, Any], None],
    ) -> None:
        super().__init__(name, calls=calls)
        self._on_call = on_call

    async def stream(self, request: Any) -> AsyncIterator[Any]:
        self._on_call(self, request)
        async for event in super().stream(request):
            yield event


def test_nothing_is_sorted_without_sorter_even_when_writer_is_set(
    db: Session, user: User, mailbox: Mailbox
) -> None:
    row = get_ai_settings(db, user, get_settings(), get_catalog(get_settings()))
    row.background_provider = row.background_model = None
    row.writer_provider, row.writer_model = "openai", "gpt-6.1-terra"
    db.commit()

    email = add(db, mailbox)
    writer = _provider("openai", said("info"))
    _run_sort(db, writer)
    assert writer.requests == [] and email.category is None
    assert db.scalars(select(UsageRecord)).all() == []


def test_second_look_runs_after_first_pass_newest_first_with_same_prompt_and_commits_first(
    db: Session, user: User, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()

    e1 = add(db, mailbox, 1, subject="Oldest")
    e2 = add(db, mailbox, 2, subject="Middle")
    e3 = add(db, mailbox, 3, subject="Newest")

    trace: list[tuple[str, str, str]] = []
    committed_categories: list[str | None] = []
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    def record(provider: FakeProvider, req: Any) -> None:
        trace.append((provider.name, req.model, req.messages[0].content))
        if provider.name == "openai":
            target = e3.id if "Newest" in req.messages[0].content else e1.id
            with open_session() as own:
                stored = own.get(Email, target)
                committed_categories.append(stored.category if stored else None)

    sorter = HookProvider(
        "anthropic",
        [reply(said("unsure")), reply(said("info", False, "FYI")), reply(said("unsure"))],
        record,
    )
    writer = HookProvider(
        "openai",
        [reply(said("reply", True, "Please answer")), reply(said("noise", False, "Promo"))],
        record,
    )
    _run_sort(db, sorter, writer)

    # All pending emails go through the sorter first, then unsure ones go to the writer.
    assert [(p, m) for p, m, _ in trace] == [
        ("anthropic", "claude-haiku-5-5"),
        ("anthropic", "claude-haiku-5-5"),
        ("anthropic", "claude-haiku-5-5"),
        ("openai", "gpt-6.1-terra"),
        ("openai", "gpt-6.1-terra"),
    ]
    assert "Newest" in trace[0][2] and "Middle" in trace[1][2] and "Oldest" in trace[2][2]
    assert "Newest" in trace[3][2] and "Oldest" in trace[4][2]
    # Sorter's "unsure" was already stored and committed when each second look began.
    assert committed_categories == ["unsure", "unsure"]

    # Writer receives the exact same system prompt and text as the sorter, with no tools.
    assert writer.requests[0].system == sorter.requests[0].system
    assert writer.requests[0].messages == sorter.requests[0].messages
    assert writer.requests[1].system == sorter.requests[2].system
    assert writer.requests[1].messages == sorter.requests[2].messages
    assert all(r.tools == () for r in writer.requests)

    assert (e3.category, e3.urgent, e3.summary) == ("reply", True, "Please answer")
    assert (e2.category, e2.urgent, e2.summary) == ("info", False, "FYI")
    assert (e1.category, e1.urgent, e1.summary) == ("noise", False, "Promo")

    # Exactly one notice job, for the email that ended in "reply".
    (job,) = db.scalars(select(Job))
    assert (job.kind, job.urgent, job.user_id, job.payload) == (
        mail.JOB_KIND,
        False,
        user.id,
        {"email_id": str(e3.id)},
    )

    records = db.scalars(select(UsageRecord)).all()
    assert len(records) == 5 and all(r.background is True for r in records)
    assert [(r.provider, r.model) for r in records].count(("anthropic", "claude-haiku-5-5")) == 3
    assert [(r.provider, r.model) for r in records].count(("openai", "gpt-6.1-terra")) == 2


def test_second_look_skips_when_writer_equals_sorter_and_runs_when_model_differs(
    db: Session, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "anthropic", "claude-haiku-5-5"
    db.commit()
    same = add(db, mailbox, 1)
    p1 = _provider("anthropic", said("unsure"), said("info"))
    _run_sort(db, p1)
    assert len(p1.requests) == 1 and same.category == "unsure"

    settings.writer_provider, settings.writer_model = "anthropic", "claude-sonnet-5-5"
    db.commit()
    diff = add(db, mailbox, 2)
    p2 = _provider("anthropic", said("unsure"), said("info", False, "Upgraded"))
    _run_sort(db, p2)
    assert [r.model for r in p2.requests] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert (diff.category, diff.summary) == ("info", "Upgraded")


@pytest.mark.parametrize(
    "sorter_script",
    [
        reply(said("unsure")),
        reply("not json"),
        reply(stop="refusal"),
        reply('{"category": "rep', stop="max_tokens"),
    ],
)
def test_second_look_triggers_for_every_sorter_unsure_answer(
    db: Session, settings: AiSettings, mailbox: Mailbox, sorter_script: list[Any]
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    email = add(db, mailbox)
    sorter = _provider("anthropic", sorter_script)
    writer = _provider("openai", said("info", False, "Resolved"))
    _run_sort(db, sorter, writer)
    assert len(writer.requests) == 1
    assert (email.category, email.urgent, email.summary) == ("info", False, "Resolved")


def test_email_unsure_after_three_sorter_failures_gets_no_second_look(
    db: Session, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    email = add(db, mailbox)
    failure = ProviderError("invalid_request", "anthropic")
    for _ in range(MAX_ATTEMPTS):
        sorter = _provider("anthropic", failure)
        writer = _provider("openai", said("info"))
        _run_sort(db, sorter, writer)
        assert writer.requests == []
    assert (email.category, email.triage_attempts) == ("unsure", MAX_ATTEMPTS)


@pytest.mark.parametrize(
    "writer_script",
    [
        reply(said("unsure", False, "Other note")),
        reply("nonsense"),
        reply(stop="refusal"),
        reply('{"category": "info', stop="max_tokens"),
    ],
)
def test_second_look_non_decisive_answer_changes_nothing_and_is_not_retried(
    db: Session, settings: AiSettings, mailbox: Mailbox, writer_script: list[Any]
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    email = add(db, mailbox)
    sorter = _provider("anthropic", said("unsure", True, "Sorter note"))
    writer = _provider("openai", writer_script)
    _run_sort(db, sorter, writer)
    assert len(writer.requests) == 1
    assert (email.category, email.urgent, email.summary) == ("unsure", True, "Sorter note")
    assert db.scalars(select(Job)).all() == []

    # Next pass does not look at it again.
    sorter2 = _provider("anthropic", said("info"))
    writer2 = _provider("openai", said("info"))
    _run_sort(db, sorter2, writer2)
    assert sorter2.requests == [] and writer2.requests == []


@pytest.mark.parametrize("kind", ["auth", "rate_limit", "unavailable"])
def test_second_look_down_provider_skips_rest_without_raising_or_blaming(
    db: Session, settings: AiSettings, mailbox: Mailbox, kind: Any
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    e1, e2 = add(db, mailbox, 1), add(db, mailbox, 2)
    sorter = _provider("anthropic", said("unsure"))
    writer = _provider("openai", ProviderError(kind, "openai"), said("info"))
    _run_sort(db, sorter, writer)
    assert len(writer.requests) == 1
    assert (e2.category, e2.triage_attempts) == ("unsure", 0)
    assert (e1.category, e1.triage_attempts) == ("unsure", 0)

    # Not retried on the next pass.
    writer2 = _provider("openai", said("info"))
    _run_sort(db, _provider("anthropic"), writer2)
    assert writer2.requests == []


def test_second_look_other_provider_error_continues_without_changing_attempts(
    db: Session, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    e1, e2 = add(db, mailbox, 1), add(db, mailbox, 2)
    sorter = _provider("anthropic", said("unsure"))
    writer = _provider(
        "openai", ProviderError("invalid_request", "openai"), said("info", False, "Second ok")
    )
    _run_sort(db, sorter, writer)
    assert len(writer.requests) == 2
    assert (e2.category, e2.triage_attempts) == ("unsure", 0)
    assert (e1.category, e1.triage_attempts, e1.summary) == ("info", 0, "Second ok")


def test_second_look_skips_remaining_when_daily_or_monthly_limit_is_reached(
    db: Session, user: User, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    # Daily limit reached after first second look: second unsure email is skipped.
    e1, e2 = add(db, mailbox, 1), add(db, mailbox, 2)
    writer = HookProvider(
        "openai",
        [reply(said("info", False, "First ok")), reply(said("info"))],
        lambda *_: _spend_now(
            open_session, user.id, settings.background_daily_eur, background=True
        ),
    )
    _run_sort(db, _provider("anthropic", said("unsure")), writer)
    assert len(writer.requests) == 1
    assert (e2.category, e1.category) == ("info", "unsure")

    # Monthly limit reached before second look starts: writer is skipped without raising.
    db.query(UsageRecord).delete()
    db.commit()
    e3 = add(db, mailbox, 3)
    sorter = HookProvider(
        "anthropic",
        [reply(said("unsure"))],
        lambda *_: _spend_now(open_session, user.id, settings.monthly_budget_eur, background=False),
    )
    writer2 = _provider("openai", said("info"))
    _run_sort(db, sorter, writer2)
    assert writer2.requests == [] and e3.category == "unsure"


@pytest.mark.parametrize("reason", ["not_configured", "unknown_model", "unverified"])
def test_second_look_skips_without_raising_when_writer_cannot_be_used(
    db: Session,
    user: User,
    mailbox: Mailbox,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    reason: str,
) -> None:
    if reason == "unverified":
        path = tmp_path / "pricing.json"
        path.write_text(catalog_with_unverified_anthropic().model_dump_json(exclude={"fx"}))
        monkeypatch.setenv("AI_PRICING_FILE", str(path))
        get_settings.cache_clear()

    row = get_ai_settings(db, user, get_settings(), get_catalog(get_settings()))
    providers: tuple[FakeProvider, ...]
    if reason == "unverified":
        row.background_provider, row.background_model = "openai", "gpt-6-luna"
        row.writer_provider, row.writer_model = "anthropic", "claude-sonnet-5-5"
        providers = (_provider("openai", said("unsure")), _provider("anthropic", said("info")))
    else:
        row.background_provider, row.background_model = "anthropic", "claude-haiku-5-5"
        row.writer_provider = "openai"
        row.writer_model = "retired-model" if reason == "unknown_model" else "gpt-6.1-terra"
        providers = (
            (_provider("anthropic", said("unsure")),)
            if reason == "not_configured"
            else (_provider("anthropic", said("unsure")), _provider("openai", said("info")))
        )
    db.commit()

    email = add(db, mailbox)
    _run_sort(db, *providers)
    assert email.category == "unsure"
    if len(providers) == 2:
        assert providers[1].requests == []


@pytest.mark.parametrize("reason", ["stopping", "provider_down", "daily_limit"])
def test_no_second_look_when_first_pass_stops_early(
    db: Session, user: User, settings: AiSettings, mailbox: Mailbox, reason: str
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    e1, e2 = add(db, mailbox, 1), add(db, mailbox, 2)
    writer = _provider("openai", said("info"))

    if reason == "stopping":
        turns = iter([False, True, False, False])
        sorter = _provider("anthropic", said("unsure"))
        _run_sort(db, sorter, writer, stopping=lambda: next(turns))
    elif reason == "provider_down":
        sorter = _provider("anthropic", said("unsure"), ProviderError("unavailable", "anthropic"))
        _run_sort(db, sorter, writer)
    else:
        sorter = HookProvider(
            "anthropic",
            [reply(said("unsure")), reply(said("unsure"))],
            lambda *_: _spend_now(
                open_session, user.id, settings.background_daily_eur, background=True
            ),
        )
        _run_sort(db, sorter, writer)

    assert writer.requests == []
    assert e2.category == "unsure" and e1.category is None


def test_stopping_is_checked_before_each_second_look(
    db: Session, settings: AiSettings, mailbox: Mailbox
) -> None:
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    e1, e2 = add(db, mailbox, 1), add(db, mailbox, 2)
    turns = iter([False, False, False, True])
    sorter = _provider("anthropic", said("unsure"))
    writer = _provider("openai", said("info", False, "First"), said("info"))
    _run_sort(db, sorter, writer, stopping=lambda: next(turns))
    assert len(sorter.requests) == 2 and len(writer.requests) == 1
    assert (e2.category, e1.category) == ("info", "unsure")


# --- when it stops ---------------------------------------------------------------------------


def told(db: Session) -> list[str]:
    return list(db.scalars(select(Notification.text)))


@pytest.mark.parametrize("wait", [False, True])
def test_the_owner_is_told_once_that_email_is_not_being_sorted(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort, wait: bool
) -> None:
    """A key that is refused, at once. A provider that is down, only if it goes on for an hour."""
    failure = ProviderError("unavailable" if wait else "auth", "anthropic")
    add(db, mailbox)
    sort(failure)
    assert mailbox.sorting_error == ("provider" if wait else "key")
    assert len(told(db)) == (not wait)
    mailbox.sorting_error_since = utcnow() - timedelta(hours=1, minutes=1)
    sort(failure)
    sort(failure)
    (text,) = told(db)
    assert "not being sorted" in text

    sort()
    assert mailbox.sorting_error is None and mailbox.sorting_error_since is None
    add(db, mailbox, 2)
    sort(ProviderError("auth", "anthropic"))
    assert len(told(db)) == 2  # it had worked: this is another problem


def test_what_arrived_while_nothing_was_sorted_is_sorted_later(
    db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    day = timedelta(days=1)
    waiting = add(db, mailbox, 1)
    sort(ProviderError("auth", "anthropic"))
    before = add(db, mailbox, 2, created_at=utcnow() - 12 * day)
    waiting.created_at = utcnow() - 9 * day
    mailbox.sorting_error_since = utcnow() - 9 * day
    sort()
    assert (waiting.category, before.category) == ("reply", None)


def test_the_status_says_why_email_is_not_sorted(
    client: TestClient, csrf: str, db: Session, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    _spend_now(
        sessionmaker(bind=db.get_bind()),
        settings.user_id,
        Decimal(settings.background_daily_eur),
        background=True,
    )
    add(db, mailbox)
    sort()
    assert client.get("/api/v1/mail/status").json()["sorting_error"] == "budget"


# --- drafts that nobody asked for ------------------------------------------------------------


def propose(db: Session, *providers: FakeProvider) -> None:
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    model = BackgroundModel(
        open_session,
        config=get_settings(),
        registry=cast(ProviderRegistry, FakeRegistry(*providers)),
        load_catalog=lambda: get_catalog(get_settings()),
    )
    try:
        db.commit()
        propose_drafts(open_session, model, EMAIL, lambda: False)
    finally:
        model.close()
    db.expire_all()


def drafts(db: Session) -> dict[str, tuple[str, bool]]:
    rows = db.execute(select(Email.subject, Draft.text, Draft.proposed).join(Email))
    return {subject: (text, proposed) for subject, text, proposed in rows}


@pytest.fixture
def auto(db: Session, settings: AiSettings) -> AiSettings:
    settings.auto_draft = True
    settings.writer_provider, settings.writer_model = "openai", "gpt-6.1-terra"
    db.commit()
    return settings


def test_a_draft_is_proposed_only_for_a_recent_email_that_needs_a_reply(
    db: Session, user: User, auto: AiSettings, mailbox: Mailbox
) -> None:
    add(db, mailbox, 1, subject="Reply", category="reply")
    add(db, mailbox, 2, subject="Info", category="info")
    add(db, mailbox, 3, subject="Unsorted")
    add(db, mailbox, 4, subject="Old", category="reply", created_at=utcnow() - timedelta(days=3))
    mine = add(db, mailbox, 5, subject="Mine", category="reply")
    mail.save_draft(db, user, mine.id, "My words")
    writer = _provider("openai", "Friday works.")
    propose(db, writer)
    (request,) = writer.requests
    assert request.tools == () and "When can we meet?" in request.messages[0].content
    assert drafts(db) == {"Reply": ("Friday works.", True), "Mine": ("My words", False)}
    assert db.scalars(select(Job)).all() == []  # it sends nothing and tells nobody

    # The owner deletes it: CIELITH does not insist.
    mail.delete_draft(db, user, db.scalars(select(Email.id).where(Email.subject == "Reply")).one())
    propose(db, writer)
    assert len(writer.requests) == 1


def test_no_draft_is_proposed_until_the_owner_turns_it_on(
    db: Session, auto: AiSettings, mailbox: Mailbox
) -> None:
    auto.auto_draft = False
    add(db, mailbox, category="reply")
    writer = _provider("openai", "Friday works.")
    propose(db, writer)
    assert writer.requests == [] and drafts(db) == {}


def test_proposed_drafts_leave_half_of_the_day_for_sorting(
    db: Session, auto: AiSettings, mailbox: Mailbox
) -> None:
    spent = Decimal(auto.background_daily_eur) / 2
    _spend_now(sessionmaker(bind=db.get_bind()), auto.user_id, spent, background=True)
    email = add(db, mailbox, category="reply")
    writer = _provider("openai", "Friday works.")
    propose(db, writer)
    assert writer.requests == [] and not email.draft_tried  # tomorrow
    add(db, mailbox, 2)
    sorter = _provider("anthropic", said("info"))
    _run_sort(db, sorter)
    assert len(sorter.requests) == 1


def test_a_draft_that_fails_is_tried_once_and_a_provider_that_is_down_again(
    db: Session, auto: AiSettings, mailbox: Mailbox
) -> None:
    email = add(db, mailbox, category="reply")
    propose(db, _provider("openai", ProviderError("unavailable", "openai")))
    assert not email.draft_tried
    propose(db, _provider("openai", ProviderError("invalid_request", "openai")))
    assert email.draft_tried and drafts(db) == {}


def test_a_proposed_draft_never_replaces_what_the_owner_wrote_meanwhile(
    db: Session, user: User, auto: AiSettings, mailbox: Mailbox
) -> None:
    email = add(db, mailbox, category="reply")
    open_session = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    def write(*_: Any) -> None:
        with open_session() as own:
            mail.save_draft(own, user, email.id, "My words")
            own.commit()

    propose(db, HookProvider("openai", [reply("Friday works.")], write))
    assert drafts(db) == {"Subject 1": ("My words", False)}


def test_a_draft_that_the_owner_changes_is_theirs_and_an_old_one_is_erased(
    db: Session, user: User, auto: AiSettings, mailbox: Mailbox
) -> None:
    email = add(db, mailbox, category="reply")
    propose(db, _provider("openai", "Friday works."))
    mail.save_draft(db, user, email.id, "Friday works. Ana")
    assert drafts(db) == {"Subject 1": ("Friday works. Ana", False)}
    for days, left in ((29, 1), (31, 0)):
        db.execute(update(Draft).values(updated_at=utcnow() - timedelta(days=days)))
        db.expunge_all()
        mail.erase_old_content(db)
        assert len(db.scalars(select(Draft)).all()) == left
