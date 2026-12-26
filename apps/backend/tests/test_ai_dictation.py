"""Turning what the owner says into text (ADR 0018). Nothing here talks to a real provider."""

import asyncio
import io
import json
import logging
import wave
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.dictation import MAX_BYTES, SAMPLE_RATE
from app.ai.models import AiSettings, UsageRecord
from app.ai.pricing import load_catalog
from app.ai.providers.base import ErrorKind, ProviderError, Transcript
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.providers.registry import ProviderRegistry, get_provider_registry
from app.core.config import Settings, get_settings
from app.modules.conversations.models import Message
from app.modules.users.models import User
from tests.ai_fakes import FakeProvider, FakeRegistry
from tests.conftest import login

URL = "/api/v1/ai/transcriptions"
SETTINGS = "/api/v1/ai/settings"
SECOND = b"\x01\x00" * SAMPLE_RATE


class Listener(FakeProvider):
    def __init__(self, heard: str | Exception = "Buy milk") -> None:
        super().__init__()
        self.heard = heard
        self.recordings: list[tuple[bytes, str]] = []

    async def transcribe(self, wav: bytes, *, model: str, timeout_seconds: float) -> Transcript:
        self.recordings.append((wav, model))
        if isinstance(self.heard, Exception):
            raise self.heard
        return Transcript(self.heard, "es")


def use(client: TestClient, *providers: FakeProvider) -> None:
    registry = FakeRegistry(*providers)
    client.app.dependency_overrides[get_provider_registry] = lambda: registry  # type: ignore[attr-defined]


def turn_on(client: TestClient, csrf: str, **more: Any) -> Any:
    body = {"dictation_enabled": True, **more}
    return client.patch(SETTINGS, json=body, headers={"X-CSRF-Token": csrf})


def dictate(client: TestClient, csrf: str, samples: bytes = SECOND) -> Any:
    return client.post(
        URL, content=samples, headers={"X-CSRF-Token": csrf, "Content-Type": "audio/pcm"}
    )


def code_of(res: Any) -> str:
    return str(res.json()["error"]["code"])


def test_a_recording_becomes_text_and_its_cost_is_recorded(
    client: TestClient, csrf: str, db: Session
) -> None:
    listener = Listener()
    use(client, listener)
    assert turn_on(client, csrf).status_code == 200

    res = dictate(client, csrf, SECOND * 20)

    assert (res.status_code, res.json()) == (200, {"text": "Buy milk", "language": "es"})
    [(sent, model)] = listener.recordings
    assert model == "gpt-transcribe"
    with wave.open(io.BytesIO(sent)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth()) == (1, 2)
        assert (audio.getframerate(), audio.getnframes()) == (SAMPLE_RATE, SAMPLE_RATE * 20)
    record = db.scalars(select(UsageRecord)).one()
    # A third of a minute, with the margin of the exchange rate.
    assert record.cost == Decimal("0.0045") / 3 * Decimal("1.05")
    assert (record.provider, record.model, record.status) == (
        "openai",
        "gpt-transcribe",
        "completed",
    )
    assert record.background is False and record.pricing["per_minute_usd"] == "0.0045"
    usage = client.get("/api/v1/ai/usage").json()
    assert usage["spent_eur"] == float(record.cost)
    # It only goes back to the box: no message, and the chat model is not called.
    assert db.scalars(select(Message)).all() == [] and listener.requests == []


def test_it_is_off_until_the_owner_turns_it_on(client: TestClient, csrf: str, db: Session) -> None:
    listener = Listener()
    use(client, listener)
    settings = client.get(SETTINGS).json()
    assert (settings["dictation_enabled"], settings["dictation_available"]) == (False, True)
    assert settings["dictation_per_minute_usd"] == 0.0045
    assert settings["limits"]["max_dictation_seconds"] == 120

    res = dictate(client, csrf)

    assert (res.status_code, code_of(res)) == (409, "dictation_off")
    assert listener.recordings == [] and db.scalars(select(UsageRecord)).all() == []
    refused = client.patch(
        SETTINGS, json={"dictation_enabled": None}, headers={"X-CSRF-Token": csrf}
    )
    assert refused.status_code == 422


def test_it_needs_a_session_and_the_csrf_token(client: TestClient, csrf: str) -> None:
    listener = Listener()
    use(client, listener)
    turn_on(client, csrf)
    assert client.post(URL, content=SECOND).status_code == 403
    client.cookies.clear()
    assert dictate(client, csrf).status_code == 401
    assert listener.recordings == []


def test_the_limit_is_measured_on_the_audio_itself(client: TestClient, csrf: str) -> None:
    listener = Listener()
    use(client, listener)
    turn_on(client, csrf)
    assert dictate(client, csrf, b"\0" * MAX_BYTES).status_code == 200
    long = dictate(client, csrf, b"\0" * (MAX_BYTES + 2))
    assert (long.status_code, code_of(long)) == (413, "recording_too_long")
    for damaged in (b"", b"\0" * 3):
        res = dictate(client, csrf, damaged)
        assert (res.status_code, code_of(res)) == (422, "unusable_audio")
    assert len(listener.recordings) == 1


def test_it_stops_at_the_monthly_budget(client: TestClient, csrf: str, db: Session) -> None:
    listener = Listener()
    use(client, listener)
    turn_on(client, csrf, monthly_budget_eur=1)
    dictate(client, csrf)
    record = db.scalars(select(UsageRecord)).one()
    record.cost = Decimal("0.9999")
    db.commit()

    res = dictate(client, csrf, SECOND * 60)

    assert (res.status_code, code_of(res)) == (402, "budget_exceeded")
    assert len(listener.recordings) == 1


def test_it_needs_the_key_of_the_provider(client: TestClient, csrf: str) -> None:
    use(client)
    turn_on(client, csrf)
    assert client.get(SETTINGS).json()["dictation_available"] is False
    res = dictate(client, csrf)
    assert (res.status_code, code_of(res)) == (409, "provider_not_configured")


def test_an_unverified_model_is_not_used(
    client: TestClient, csrf: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    document = json.loads(load_catalog().model_dump_json(exclude={"fx"}))
    document["providers"]["openai"]["transcription"]["verification"] = {
        "metadata": "unverified",
        "live_access": "unverified",
        "last_checked_on": None,
        "source": None,
    }
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(document))
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()
    listener = Listener()
    use(client, listener)
    settings = turn_on(client, csrf).json()
    assert settings["dictation_available"] is False
    assert settings["dictation_per_minute_usd"] is None
    assert code_of(dictate(client, csrf)) == "model_not_verified"
    assert listener.recordings == []


@pytest.mark.parametrize(("kind", "kept"), [("unavailable", 0), ("timeout", 1)])
def test_a_failure_is_explained_and_costs_only_if_it_may_have_been_billed(
    client: TestClient, csrf: str, db: Session, kind: ErrorKind, kept: int
) -> None:
    use(client, Listener(ProviderError(kind, "openai", "private detail")))
    turn_on(client, csrf)

    res = dictate(client, csrf)

    assert (res.status_code, code_of(res)) == (502, "dictation_failed")
    assert "private detail" not in res.text
    records = db.scalars(select(UsageRecord)).all()
    assert [r.status for r in records] == ["error"] * kept


def test_what_is_said_is_never_logged(
    client: TestClient, csrf: str, caplog: pytest.LogCaptureFixture
) -> None:
    use(client, Listener("my secret plan"))
    turn_on(client, csrf)
    with caplog.at_level(logging.DEBUG):
        dictate(client, csrf)
    assert "secret plan" not in caplog.text


def test_each_owner_has_their_own_choice(
    client: TestClient, csrf: str, db: Session, other_user: User
) -> None:
    use(client, Listener())
    turn_on(client, csrf)
    other = login(client, "x" * 12, other_user.email)
    assert client.get(SETTINGS).json()["dictation_enabled"] is False
    assert code_of(dictate(client, other)) == "dictation_off"
    assert sorted(s.dictation_enabled for s in db.scalars(select(AiSettings))) == [False, True]


def ask_openai(answer: httpx.Response) -> tuple[Transcript, httpx.Request]:
    seen: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        await request.aread()
        seen.append(request)
        return answer

    provider = OpenAIProvider("sk-test", max_retries=0, transport=httpx.MockTransport(handle))
    heard = asyncio.run(provider.transcribe(b"RIFF-audio", model="m-1", timeout_seconds=5))
    return heard, seen[0]


def test_openai_gets_a_form_with_the_file_and_the_model() -> None:
    heard, request = ask_openai(httpx.Response(200, json={"text": " Buy milk.\n", "languages": []}))
    assert heard == Transcript("Buy milk.", "")
    assert str(request.url) == "https://api.openai.com/v1/audio/transcriptions"
    assert request.headers["Authorization"] == "Bearer sk-test"
    assert request.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="model"\r\n\r\nm-1' in request.content
    assert b'name="file"; filename="speech.wav"' in request.content
    assert b"RIFF-audio" in request.content


@pytest.mark.parametrize(
    ("languages", "expected"),
    [
        ([{"code": "es"}, {"code": "en"}], "es"),
        ([{"code": "zh-cn"}], "zh-cn"),
        ([{"code": "<b>"}], ""),
        ([{}], ""),
        (["es"], ""),
        (None, ""),
    ],
)
def test_the_language_is_a_code_or_nothing(languages: Any, expected: str) -> None:
    heard, _ = ask_openai(httpx.Response(200, json={"text": "Hola", "languages": languages}))
    assert heard == Transcript("Hola", expected)


@pytest.mark.parametrize("answer", [{}, {"text": None}, {"text": 3}])
def test_an_answer_without_text_is_an_error(answer: dict[str, Any]) -> None:
    with pytest.raises(ProviderError, match="unknown"):
        ask_openai(httpx.Response(200, json=answer))


def test_only_an_adapter_that_can_listen_is_asked() -> None:
    config = Settings(_env_file=None, openai_api_key="sk-a", anthropic_api_key="sk-b")
    registry = ProviderRegistry(config)
    assert registry.transcriber("openai").name == "openai"
    with pytest.raises(ProviderError, match="invalid_request"):
        registry.transcriber("anthropic")
