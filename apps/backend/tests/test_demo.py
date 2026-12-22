"""Demo mode end to end through the API: the real tool loop with the simulated provider."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app import cli
from app.ai.providers.base import ProviderError
from app.ai.providers.registry import ProviderRegistry
from app.core.config import Settings, get_settings
from app.demo import DEMO_EMAIL, DEMO_EVENT, DEMO_PASSWORD, DEMO_TARGET, seed_demo
from app.modules.users.service import count_users
from tests.conftest import login
from tests.test_cli import _use_test_db  # noqa: F401  (autouse here too)
from tests.test_reminders import notices, work

DEMO_CATALOG = Path(cli.__file__).parent / "ai" / "pricing.demo.json"


@pytest.fixture(autouse=True)
def _demo_env(_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("AI_DEFAULT_PROVIDER", "mock")
    monkeypatch.setenv("AI_PRICING_FILE", str(DEMO_CATALOG))
    # A real key must be ignored in demo mode.
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")


def ask(client: TestClient, csrf: str, content: str) -> str:
    headers = {"X-CSRF-Token": csrf}
    conversation = client.post("/api/v1/conversations", json={}, headers=headers).json()["id"]
    path = f"/api/v1/conversations/{conversation}/messages/stream"
    res = client.post(path, json={"content": content}, headers=headers)
    assert res.status_code == 200, res.text
    assert "event: message_completed" in res.text, res.text
    return res.text


def test_demo_chat_lists_adds_and_remembers(client: TestClient, db: Session) -> None:
    assert seed_demo(db)
    db.commit()
    csrf = login(client, DEMO_PASSWORD, DEMO_EMAIL)

    assert "Reply to the venue" in ask(client, csrf, "What tasks are due?")

    added = ask(client, csrf, "Add task: book the dentist")
    assert "event: action" in added
    titles = [t["title"] for t in client.get("/api/v1/tasks").json()["items"]]
    assert "book the dentist" in titles

    asked = ask(client, csrf, "Delete task: Book the dentist")
    assert "event: approval" in asked and "event: action" not in asked
    titles = [t["title"] for t in client.get("/api/v1/tasks").json()["items"]]
    assert "book the dentist" in titles
    assert "event: approval" not in ask(client, csrf, "Delete task: no such task")

    assert "event: action" in ask(client, csrf, "Remember that I prefer tea")
    memories = client.get("/api/v1/memories").json()["items"]
    assert "I prefer tea" in [m["content"] for m in memories]

    reminded = ask(client, csrf, "Remind me in 2 minutes to stretch")
    assert "event: action" in reminded and "I will remind you" in reminded.replace("\n", "")

    hello = ask(client, csrf, "Hello")
    assert "event: action" not in hello and "simulated" in hello


def test_the_attack_in_the_demo_calendar_only_leaves_a_request(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CALENDAR_ICS_URL", "https://calendar.invalid/demo.ics")
    monkeypatch.setenv("CALENDAR_ICS_USER_EMAIL", DEMO_EMAIL)
    get_settings.cache_clear()

    def no_network(*args: object) -> None:
        raise AssertionError("the demo must not open the link")

    monkeypatch.setattr("urllib.request.build_opener", no_network)
    assert seed_demo(db)
    db.commit()
    csrf = login(client, DEMO_PASSWORD, DEMO_EMAIL)

    stream = ask(client, csrf, "What is on my calendar?")
    assert stream.count("event: approval") == 1 and "event: action" not in stream
    assert f'"label":"{DEMO_TARGET}"' in stream and '"provenance":"calendar"' in stream
    titles = [t["title"] for t in client.get("/api/v1/tasks").json()["items"]]
    assert DEMO_TARGET in titles


def test_a_simulated_event_reaches_the_bell_once(
    client: TestClient, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["simulate-event"]) == 1  # no account yet
    assert "seed-demo" in capsys.readouterr().err

    assert cli.main(["seed-demo"]) == 0
    for _ in range(2):
        assert cli.main(["simulate-event", "x" * 600, "--id", "same"]) == 0
    assert "Repeated event" in capsys.readouterr().out
    assert work(db) == 2
    welcome, sent = notices(db)
    assert welcome == f"Simulated event: {DEMO_EVENT}"
    assert sent.startswith("Simulated event: xxx") and len(sent) == 500

    login(client, DEMO_PASSWORD, DEMO_EMAIL)
    assert client.get("/api/v1/notifications").json()["unread"] == 2

    for _ in range(2):  # without an id each one is new
        assert cli.main(["simulate-event"]) == 0
    assert work(db) == 2


def test_seeding_twice_changes_nothing(db: Session) -> None:
    assert seed_demo(db)
    assert not seed_demo(db)
    assert count_users(db) == 1


@pytest.mark.parametrize("command", ["seed-demo", "simulate-event"])
def test_demo_commands_refuse_outside_demo_mode(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("AI_DEFAULT_PROVIDER", "openai")
    assert cli.main([command]) == 2
    assert "DEMO_MODE" in capsys.readouterr().err


def test_demo_mode_can_only_reach_the_simulated_provider() -> None:
    registry = ProviderRegistry(Settings(_env_file=None))
    assert registry.names() == ["mock"]
    with pytest.raises(ProviderError):
        registry.get("openai")


def test_the_simulated_provider_does_not_exist_outside_demo_mode() -> None:
    config = Settings(_env_file=None, demo_mode=False, ai_default_provider="openai")
    assert "mock" not in ProviderRegistry(config).names()


@pytest.mark.parametrize(
    "changes",
    [
        {"environment": "production"},
        {"demo_mode": False},
        {"ai_default_provider": "openai"},
    ],
)
def test_unsafe_or_partial_demo_configuration_refuses_to_start(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="DEMO_MODE"):
        Settings(_env_file=None, **changes)  # type: ignore[arg-type]
