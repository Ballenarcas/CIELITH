"""Sorting new email: a stranger wrote it, so whatever it says only moves that one email."""

import json
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any, cast

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import mail_worker
from app.ai.background import BackgroundModel
from app.ai.mail_triage import MAX_ATTEMPTS, TEXT_CHARS, parse_answer, sort_new
from app.ai.models import AiSettings, UsageRecord
from app.ai.providers.base import ProviderError
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.api.deps import get_catalog
from app.core.config import Settings, get_settings
from app.core.time import utcnow
from app.modules.events.models import Job
from app.modules.mail import service as mail
from app.modules.mail.models import Email, Mailbox
from app.modules.notifications.models import Notification
from app.modules.users.models import User
from app.worker import HANDLERS
from tests.ai_fakes import FakeProvider, FakeRegistry, reply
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
    db: Session, user: User, settings: AiSettings, mailbox: Mailbox, sort: Sort
) -> None:
    add(db, mailbox, 1)
    add(db, mailbox, 2, subject="Dinner")
    add(db, mailbox, 3)
    sort(said("info"), said("reply", True, "Call 555 now"), "nonsense")
    (job,) = db.scalars(select(Job))
    # Not urgent, whatever the email says: it waits for the end of the quiet hours.
    assert (job.kind, job.urgent, job.user_id) == (mail.JOB_KIND, False, user.id)
    HANDLERS[job.kind](db, job)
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
