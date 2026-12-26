"""Reading answers aloud with the voice of the server. The voice here is a fake one."""

import io
import wave
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.speech import MAX_LENGTH, Voice, get_voice, parse_pronunciation, split

SOUNDS = parse_pronunciation("Masutá = mastaa\nKai = かい\nRiokai = りょうかい")


class FakeVoice(Voice):
    def __init__(self) -> None:
        self.said: list[tuple[str, str]] = []

    def say(self, text: str, language: str) -> tuple[list[float], int]:
        self.said.append((text, language))
        # Silence around it, a quiet moment, and louder than what fits in a file.
        return [0.0] * 9 + [2.0, 0.25, -2.0] + [0.001] * 9, 8


@pytest.fixture
def voice(client: TestClient) -> FakeVoice:
    fake = FakeVoice()
    assert isinstance(client.app, FastAPI)
    client.app.dependency_overrides[get_voice] = lambda: fake
    return fake


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("Hola, Masutá.", [("Hola, mastaa.", "es")]),
        ("Kai. Masutá, tiene dos.", [("かい", "ja"), ("mastaa, tiene dos.", "es")]),
        ("Riokai.", [("りょうかい", "ja")]),
        ("Dijo kai, y ya.", [("Dijo ", "es"), ("かい", "ja"), ("y ya.", "es")]),
        # Only whole words, and a text without any of them is left as it is.
        ("Kairos llega.", [("Kairos llega.", "es")]),
        ("...", [("...", "es")]),
    ],
)
def test_a_word_is_said_as_its_owner_wrote_it(text: str, parts: list[tuple[str, str]]) -> None:
    assert split(text, "es", SOUNDS) == parts


def test_reads_a_sentence_with_the_pronunciation_of_the_owner(
    client: TestClient, csrf: str, voice: FakeVoice
) -> None:
    headers = {"X-CSRF-Token": csrf}
    saved = client.patch(
        "/api/v1/ai/settings", json={"pronunciation": " Kai = かい\n\n"}, headers=headers
    )
    assert saved.json()["pronunciation"] == "Kai = かい"

    res = client.post(
        "/api/v1/ai/speech", json={"text": "Kai. Hecho.", "language": "es"}, headers=headers
    )
    assert res.headers["content-type"] == "audio/wav"
    assert voice.said == [("かい", "ja"), ("Hecho.", "es")]
    with wave.open(io.BytesIO(res.content)) as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 8)
        # Without the silence that the voice leaves around, and with a short pause after each one.
        frames = memoryview(audio.readframes(99)).cast("h").tolist()
        assert frames == [32_767, int(0.55 * 32_767), -32_767, 0, 0] * 2


@pytest.mark.parametrize("value", [None, "Kai", "= かい", "Kai =", "a = b\nc", "x" * 2001])
def test_a_pronunciation_that_cannot_be_read_is_refused(
    client: TestClient, csrf: str, value: str | None
) -> None:
    res = client.patch(
        "/api/v1/ai/settings", json={"pronunciation": value}, headers={"X-CSRF-Token": csrf}
    )
    assert res.status_code == 422


@pytest.mark.parametrize("text", ["", "x" * (MAX_LENGTH + 1)])
def test_what_is_empty_or_too_long_is_not_read(
    client: TestClient, csrf: str, voice: FakeVoice, text: str
) -> None:
    body = {"text": text, "language": "es"}
    res = client.post("/api/v1/ai/speech", json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 422
    assert voice.said == []


def test_reading_needs_a_session_and_the_csrf_token(client: TestClient, voice: FakeVoice) -> None:
    body = {"text": "Hola.", "language": "es"}
    assert client.post("/api/v1/ai/speech", json=body).status_code in (401, 403)
    assert voice.said == []


def test_a_server_without_the_voice_says_so(client: TestClient, csrf: str, tmp_path: Path) -> None:
    assert isinstance(client.app, FastAPI)
    client.app.dependency_overrides[get_voice] = lambda: Voice(tmp_path)
    body = {"text": "Hola.", "language": "es"}
    res = client.post("/api/v1/ai/speech", json=body, headers={"X-CSRF-Token": csrf})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "voice_unavailable"
