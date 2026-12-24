"""The HTTP under the provider adapters: event parsing, retries, timeouts and errors."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

import httpx
import pytest

from app.ai.providers.base import ProviderError
from app.ai.providers.transport import EventParser, ProviderTransport

SECRET = "sk-very-secret"  # noqa: S105

STREAM = (
    ": ping\r\n\r\n"
    'event: a\r\ndata: {"text":\r\ndata: "ñ\u2028€"}\r\n\r\n'  # one event in two data lines
    'id: 7\nretry: 10\nunknown: x\ndata:{"n":1}\n\n'
    "event: empty\n\n"
    'data: {"n":2}\r\r'
    'data: {"n":"cut off"}'  # never finished: not an event
).encode()
EVENTS = ['{"text":\n"ñ\u2028€"}', '{"n":1}', '{"n":2}']


@pytest.mark.parametrize("size", [1, 2, 3, 7, 64, len(STREAM)])
def test_events_do_not_depend_on_where_the_chunks_are_cut(size: int) -> None:
    parser = EventParser()
    found: list[str] = []
    for start in range(0, len(STREAM), size):
        found += parser.feed(STREAM[start : start + size])
    assert found == EVENTS


class Chunks(httpx.AsyncByteStream):
    """A body that sends each chunk, or raises it, or waits that many seconds."""

    def __init__(self, *chunks: bytes | Exception | float) -> None:
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if isinstance(chunk, Exception):
                raise chunk
            if isinstance(chunk, bytes):
                yield chunk
            else:
                await asyncio.sleep(chunk)

    async def aclose(self) -> None:
        self.closed = True


Answer = httpx.Response | Exception


class Server:
    """Gives the answers in order and counts the requests."""

    def __init__(self, *answers: Answer) -> None:
        self._answers = list(answers)
        self.bodies: list[Any] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits between attempts, without waiting."""
    seen: list[float] = []

    async def sleep(seconds: float) -> None:
        seen.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return seen


def run(
    server: Callable[[httpx.Request], httpx.Response],
    *,
    retries: int = 1,
    read_timeout: float = 30.0,
) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        http = ProviderTransport(
            "acme",
            "https://api.example.com/v1",
            {"Authorization": f"Bearer {SECRET}"},
            max_retries=retries,
            transport=httpx.MockTransport(server),
        )
        async with aclosing(http.events("/x", {"q": "ñ\ud83d"}, read_timeout)) as events:
            return [event async for event in events]

    return asyncio.run(go())


def ok(*chunks: bytes | Exception | float) -> httpx.Response:
    return httpx.Response(200, stream=Chunks(*(chunks or (b'data: {"n":1}\n\n',))))


def test_stops_at_done_and_closes_the_connection() -> None:
    body = Chunks(b'data: {"n":1}\n\ndata: [DONE]\n\n', b'data: {"n":2}\n\n')
    assert run(Server(httpx.Response(200, stream=body))) == [{"n": 1}]
    assert body.closed


@pytest.mark.parametrize(
    ("status", "kind", "attempts"),
    [
        (400, "invalid_request", 1),
        (401, "auth", 1),
        (402, "rate_limit", 1),
        (403, "auth", 1),
        (404, "invalid_request", 1),
        (418, "unknown", 1),
        (302, "unknown", 1),  # never followed: the key only goes to the provider
        (408, "unknown", 2),
        (409, "unknown", 2),
        (429, "rate_limit", 2),
        (500, "unavailable", 2),
        (529, "unavailable", 2),
    ],
)
def test_status_errors(
    status: int,
    kind: str,
    attempts: int,
    waits: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    headers = {"location": "https://elsewhere.example"}
    server = Server(*(httpx.Response(status, text="your prompt", headers=headers),) * 2)
    with pytest.raises(ProviderError) as raised:
        run(server)
    assert (raised.value.kind, raised.value.detail) == (kind, f"HTTP {status}")
    assert len(server.bodies) == attempts and len(waits) == attempts - 1
    assert "your prompt" not in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ConnectError(SECRET), "unavailable"),
        (httpx.RemoteProtocolError(SECRET), "unavailable"),
        (httpx.ConnectTimeout(SECRET), "timeout"),
        (httpx.ReadTimeout(SECRET), "timeout"),
    ],
)
def test_connection_errors_are_retried_and_say_only_their_class(
    error: Exception, kind: str, waits: list[float]
) -> None:
    with pytest.raises(ProviderError) as raised:
        run(Server(error, error))
    assert raised.value.kind == kind and raised.value.detail == type(error).__name__
    # Not even chained: a traceback in the log would print it.
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert run(Server(error, ok())) == [{"n": 1}]


def test_no_retries_means_one_request(waits: list[float]) -> None:
    server = Server(httpx.Response(500))
    with pytest.raises(ProviderError):
        run(server, retries=0)
    assert len(server.bodies) == 1 and waits == []


def test_nothing_is_sent_again_once_the_answer_has_started(waits: list[float]) -> None:
    server = Server(ok(b'data: {"n":1}\n\n', httpx.ReadError("cut")), ok())
    with pytest.raises(ProviderError) as raised:
        run(server)
    assert raised.value.kind == "unavailable" and len(server.bodies) == 1 and waits == []


@pytest.mark.parametrize(
    ("status", "headers", "wait"),
    [
        (429, {"retry-after": "3"}, 3.0),
        (429, {"retry-after-ms": "250", "retry-after": "9"}, 0.25),
        (400, {"x-should-retry": "true", "retry-after": "1"}, 1.0),
        (429, {"x-should-retry": "false"}, None),
        (429, {"retry-after": "121"}, None),  # longer than anyone would wait
        (429, {"retry-after": "inf"}, None),
        (429, {"retry-after": "61"}, None),  # would not end before the total timeout
    ],
)
def test_the_provider_decides_the_wait(
    status: int, headers: dict[str, str], wait: float | None, waits: list[float]
) -> None:
    server = Server(httpx.Response(status, headers=headers), ok())
    if wait is None:
        with pytest.raises(ProviderError):
            run(server)
        assert waits == []
    else:
        assert run(server) == [{"n": 1}] and waits == [wait]


@pytest.mark.parametrize("value", ["soon", "nan", "-1", "0"])
def test_an_unusable_wait_falls_back_to_our_own(value: str, waits: list[float]) -> None:
    run(Server(httpx.Response(429, headers={"retry-after": value}), ok()))
    (wait,) = waits
    assert 0.375 <= wait <= 0.5


def test_the_wait_grows_between_attempts(waits: list[float]) -> None:
    run(Server(httpx.Response(500), httpx.Response(500), httpx.Response(500), ok()), retries=3)
    assert waits == sorted(waits) and 1.5 <= waits[-1] <= 2


def test_a_drip_of_events_cannot_outlive_the_total_timeout() -> None:
    # Every read is quick, so the read timeout alone would never stop this.
    drip: list[bytes | Exception | float] = [b": ping\n\n", 0.02] * 500
    with pytest.raises(ProviderError) as raised:
        run(Server(ok(*drip)), read_timeout=0.05)
    assert raised.value.kind == "timeout"


def test_a_slow_consumer_is_not_cancelled_by_the_total_timeout() -> None:
    async def go() -> str:
        http = ProviderTransport(
            "acme",
            "https://api.example.com",
            {},
            max_retries=0,
            transport=httpx.MockTransport(Server(ok(b'data: {"n":1}\n\n', 1.0))),
        )
        async with aclosing(http.events("/x", {}, 0.02)) as events:
            await anext(events)
            await asyncio.sleep(0.1)  # past the deadline, in the consumer's own code
            with pytest.raises(ProviderError) as raised:
                await anext(events)
            return raised.value.kind

    assert asyncio.run(go()) == "timeout"


@pytest.mark.parametrize("data", [b"data: <html>\n\n", b"data: [1]\n\n"])
def test_an_event_that_is_not_an_object_is_an_error(data: bytes) -> None:
    with pytest.raises(ProviderError) as raised:
        run(Server(ok(data)))
    assert raised.value.kind == "unknown" and "html" not in str(raised.value)


def test_the_body_survives_half_an_emoji() -> None:
    server = Server(ok())
    run(server)
    assert server.bodies == [{"q": "ñ\ud83d"}]
