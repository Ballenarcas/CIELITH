"""Provider adapters against synthetic answers, plus context and configuration units."""

import asyncio
import inspect
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from app.ai.context import build_context, system_prompt
from app.ai.orchestrator import prepare_turn, run_turn
from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.base import (
    ChatMessage,
    ChatProvider,
    Completed,
    GenerationRequest,
    ProviderError,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolResult,
    ToolRound,
    ToolSpec,
    Usage,
    generate,
)
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.api.deps import get_catalog
from app.core.config import Settings, get_settings
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Message
from app.modules.users.models import User
from tests.ai_fakes import FakeRegistry

REQUEST = GenerationRequest(
    model="some-model",
    system="Be brief.",
    messages=[
        ChatMessage("user", "Hi"),
        ChatMessage("assistant", "Hello"),
        ChatMessage("user", "?"),
    ],
    max_output_tokens=1234,
    timeout_seconds=30.0,
)


def collect(provider: ChatProvider, request: GenerationRequest = REQUEST) -> list[StreamEvent]:
    async def run() -> list[StreamEvent]:
        return [event async for event in provider.stream(request)]

    return asyncio.run(run())


# --- Anthropic -----------------------------------------------------------------------


class FakeAnthropic(httpx.AsyncBaseTransport):
    """Anthropic's side of the connection: records requests and replays SSE scripts.

    An exception among the events breaks the stream at that point.
    """

    def __init__(
        self,
        events: Sequence[dict[str, Any] | Exception] = (),
        *,
        scripts: Sequence[Sequence[dict[str, Any] | Exception]] | None = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
        error_body: str = "",
        open_error: Exception | None = None,
        counted: Any = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []  # bodies of /v1/messages
        self.counts: list[dict[str, Any]] = []  # bodies of /v1/messages/count_tokens
        self.requests: list[httpx.Request] = []
        self.closed = False
        self.closed_count = 0
        self._events = list(events)
        self._scripts = [list(s) for s in scripts] if scripts is not None else None
        self._status = status
        self._headers = headers or {}
        self._error_body = error_body
        self._open_error = open_error
        self._counted = counted

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(await request.aread())
        if request.url.path == "/v1/messages/count_tokens":
            self.counts.append(body)
            if self._open_error is not None:
                raise self._open_error
            if self._status >= 400 and self._error_body:
                return httpx.Response(self._status, text=self._error_body, headers=self._headers)
            return httpx.Response(self._status, json=self._counted, headers=self._headers)
        assert request.url.path == "/v1/messages"
        self.calls.append(body)
        if self._open_error is not None:
            raise self._open_error
        if self._status >= 400:
            return httpx.Response(self._status, text=self._error_body, headers=self._headers)
        if self._scripts is not None:
            script = self._scripts[min(len(self.calls) - 1, len(self._scripts) - 1)]
        else:
            script = self._events
        return httpx.Response(
            self._status, stream=_AnthropicBody(self, script), headers=self._headers
        )


class _AnthropicBody(httpx.AsyncByteStream):
    def __init__(self, server: FakeAnthropic, events: Sequence[dict[str, Any] | Exception]) -> None:
        self._server = server
        self._events = events

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for event in self._events:
            if isinstance(event, Exception):
                raise event
            event_type = event.get("type")
            prefix = f"event: {event_type}\n" if isinstance(event_type, str) else ""
            yield f"{prefix}data: {json.dumps(event)}\n\n".encode()

    async def aclose(self) -> None:
        self._server.closed = True
        self._server.closed_count += 1


def anthropic_provider(
    server: httpx.AsyncBaseTransport,
    *,
    api_key: str = "sk-ant-test",
    max_retries: int = 0,
) -> AnthropicProvider:
    return AnthropicProvider(api_key, max_retries=max_retries, transport=server)


def anthropic_message_start(
    *,
    input_tokens: int = 10,
    output_tokens: int = 1,
    cache_write: int | None = None,
    cache_read: int | None = None,
    usage: Any = ...,
) -> dict[str, Any]:
    if usage is ...:
        usage_dict: dict[str, Any] = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        if cache_write is not None:
            usage_dict["cache_creation_input_tokens"] = cache_write
        if cache_read is not None:
            usage_dict["cache_read_input_tokens"] = cache_read
        usage = usage_dict
    return {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [],
            "model": "some-model",
            "stop_reason": None,
            "stop_sequence": None,
            "usage": usage,
        },
    }


def anthropic_block_start(index: int, content_block: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_start", "index": index, "content_block": content_block}


def anthropic_block_delta(index: int, delta: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_delta", "index": index, "delta": delta}


def anthropic_block_stop(index: int) -> dict[str, Any]:
    return {"type": "content_block_stop", "index": index}


def anthropic_message_delta(
    stop_reason: str | None = "end_turn",
    *,
    usage: Any = ...,
    output_tokens: int = 20,
) -> dict[str, Any]:
    if usage is ...:
        usage = {"output_tokens": output_tokens}
    return {
        "type": "message_delta",
        "delta": {"stop_reason": stop_reason, "stop_sequence": None},
        "usage": usage,
    }


def anthropic_message_stop() -> dict[str, Any]:
    return {"type": "message_stop"}


def anthropic_stream(
    *chunks: str | Exception,
    stop: str | None = "end_turn",
    input_tokens: int = 10,
    output_tokens: int = 20,
    cache_write: int | None = None,
    cache_read: int | None = None,
) -> list[dict[str, Any] | Exception]:
    events: list[dict[str, Any] | Exception] = [
        anthropic_message_start(
            input_tokens=input_tokens,
            output_tokens=1,
            cache_write=cache_write,
            cache_read=cache_read,
        )
    ]
    if chunks:
        events.append(anthropic_block_start(0, {"type": "text", "text": ""}))
        for chunk in chunks:
            if isinstance(chunk, Exception):
                events.append(chunk)
            else:
                events.append(anthropic_block_delta(0, {"type": "text_delta", "text": chunk}))
        events.append(anthropic_block_stop(0))
    events.append(anthropic_message_delta(stop, output_tokens=output_tokens))
    events.append(anthropic_message_stop())
    return events


ANTHROPIC_PAYLOAD = {
    "model": "some-model",
    "max_tokens": 1234,
    "system": "Be brief.",
    "messages": [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "?"},
    ],
    "stream": True,
}
# The Claude effort values. The catalog validates them, not the adapter.
ANTHROPIC_EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def with_effort(effort: str | None) -> GenerationRequest:
    return replace(REQUEST, reasoning_effort=effort)


def test_anthropic_adapter_streams_and_reports_usage() -> None:
    server = FakeAnthropic(
        anthropic_stream("Hel", "lo", input_tokens=7, output_tokens=9, cache_read=3)
    )
    provider = anthropic_provider(server)

    assert collect(provider, with_effort("low")) == [
        TextDelta("Hel"),
        TextDelta("lo"),
        Completed(
            stop_reason="end",
            usage=Usage(input_tokens=10, output_tokens=9, cache_read_tokens=3),
        ),
    ]
    (call,) = server.calls
    # Exactly these fields: effort goes in output_config, never as a top-level `reasoning`;
    # sampling and thinking parameters are rejected by current Claude models.
    assert call == {**ANTHROPIC_PAYLOAD, "output_config": {"effort": "low"}}
    (request,) = server.requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["authorization"] == "Bearer sk-ant-test"
    assert request.headers["anthropic-version"] == "2026-10-21"
    assert request.headers["content-type"] == "application/json"
    assert request.extensions["timeout"]["read"] == 30.0
    assert server.closed is True


@pytest.mark.parametrize("effort", ANTHROPIC_EFFORTS)
def test_anthropic_sends_the_request_effort_as_output_config(effort: str) -> None:
    server = FakeAnthropic(anthropic_stream())
    collect(anthropic_provider(server), with_effort(effort))
    assert server.calls == [{**ANTHROPIC_PAYLOAD, "output_config": {"effort": effort}}]


def test_anthropic_without_an_effort_sends_no_output_config() -> None:
    # No hidden default: REQUEST leaves reasoning_effort unset, and an explicit None is
    # the same. Neither the adapter nor its constructor has an effort of its own.
    assert REQUEST.reasoning_effort is None
    for request in (REQUEST, with_effort(None)):
        server = FakeAnthropic(anthropic_stream())
        collect(anthropic_provider(server), request)
        assert server.calls == [ANTHROPIC_PAYLOAD]
    assert "effort" not in inspect.signature(AnthropicProvider).parameters


def test_anthropic_effort_ignores_the_retired_environment_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # AI_ANTHROPIC_EFFORT was retired: a value left in the environment is
    # ignored, never used to replace or fill in the request's effort.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("AI_ANTHROPIC_EFFORT", "max")
    settings = Settings()
    assert not hasattr(settings, "ai_anthropic_effort")
    provider = ProviderRegistry(settings, max_retries=0).get("anthropic")
    assert isinstance(provider, AnthropicProvider)
    server = FakeAnthropic(anthropic_stream())
    provider._http._client = httpx.AsyncClient(transport=server)  # never touch the real network
    collect(provider, with_effort(None))
    collect(provider, with_effort("medium"))
    assert server.calls == [
        ANTHROPIC_PAYLOAD,  # no effort requested: none sent, not "max"
        {**ANTHROPIC_PAYLOAD, "output_config": {"effort": "medium"}},  # not replaced by "max"
    ]


@pytest.mark.parametrize(
    ("stop", "expected"),
    [
        ("max_tokens", "max_tokens"),
        ("refusal", "refusal"),
        ("end_turn", "end"),
        ("stop_sequence", "end"),
        ("pause_turn", "end"),
        (None, "end"),
    ],
)
def test_anthropic_stop_reasons(stop: str | None, expected: str) -> None:
    server = FakeAnthropic(anthropic_stream(stop=stop))
    (completed,) = collect(anthropic_provider(server))
    assert isinstance(completed, Completed) and completed.stop_reason == expected
    assert "output_config" not in server.calls[0]  # no effort configured, none sent


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, "auth"),
        (403, "auth"),
        (402, "rate_limit"),
        (429, "rate_limit"),
        (400, "invalid_request"),
        (404, "invalid_request"),
        (500, "unavailable"),
        (529, "unavailable"),
        (418, "unknown"),
    ],
)
def test_anthropic_http_status_errors_are_normalized(status: int, kind: str) -> None:
    server = FakeAnthropic([], status=status, error_body="secret prompt echo")
    with pytest.raises(ProviderError) as before:
        collect(anthropic_provider(server), with_effort("high"))
    assert before.value.kind == kind and before.value.provider == "anthropic"
    assert "secret prompt echo" not in str(before.value)
    assert "secret prompt echo" not in before.value.message
    # The request reached the server with the request's effort; the error is still normalized.
    assert server.calls == [{**ANTHROPIC_PAYLOAD, "output_config": {"effort": "high"}}]


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ConnectTimeout("secret"), "timeout"),
        (httpx.ReadTimeout("secret"), "timeout"),
        (httpx.ConnectError("secret"), "unavailable"),
        (httpx.ReadError("secret"), "unavailable"),
    ],
)
def test_anthropic_transport_errors_before_and_during_stream_are_normalized(
    error: Exception, kind: str
) -> None:
    failing = FakeAnthropic([], open_error=error)
    with pytest.raises(ProviderError) as before:
        collect(anthropic_provider(failing), with_effort("high"))
    assert before.value.kind == kind and before.value.provider == "anthropic"
    assert "secret" not in str(before.value) and "secret" not in before.value.message

    midway = FakeAnthropic(anthropic_stream("partial", error))
    with pytest.raises(ProviderError) as during:
        collect(anthropic_provider(midway))
    assert during.value.kind == kind and during.value.provider == "anthropic"
    assert "secret" not in str(during.value) and "secret" not in during.value.message
    assert midway.closed is True


# --- OpenAI --------------------------------------------------------------------------


class FakeOpenAI(httpx.AsyncBaseTransport):
    """OpenAI's side of the connection: records each request and answers from a script.

    An exception among the events breaks the connection there.
    """

    def __init__(
        self,
        events: list[dict[str, Any] | Exception],
        *,
        status: int = 200,
        counted: Any = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []  # bodies of the generations
        self.counts: list[dict[str, Any]] = []  # bodies of the token counts
        self.requests: list[httpx.Request] = []
        self.closed = False
        self._events, self._status, self._counted = events, status, counted

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(await request.aread())
        if request.url.path == "/v1/responses/input_tokens":
            self.counts.append(body)
            return httpx.Response(self._status, json=self._counted)
        assert request.url.path == "/v1/responses"
        self.calls.append(body)
        return httpx.Response(self._status, stream=_Body(self))


class _Body(httpx.AsyncByteStream):
    def __init__(self, server: FakeOpenAI) -> None:
        self._server = server

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for event in self._server._events:
            if isinstance(event, Exception):
                raise event
            yield f"event: {event.get('type')}\ndata: {json.dumps(event)}\n\n".encode()

    async def aclose(self) -> None:
        self._server.closed = True


def openai_provider(server: httpx.AsyncBaseTransport) -> OpenAIProvider:
    return OpenAIProvider("sk-test", max_retries=0, transport=server)


def delta(text: str, kind: str = "response.output_text.delta") -> dict[str, Any]:
    return {"type": kind, "delta": text}


def final(
    kind: str = "response.completed",
    usage: tuple[int, int] | None = (11, 22),
    output: list[dict[str, Any]] | None = None,
    *,
    input_tokens_details: Any = ...,
) -> dict[str, Any]:
    reported: dict[str, Any] | None = (
        {"input_tokens": usage[0], "output_tokens": usage[1]} if usage else None
    )
    if reported is not None and input_tokens_details is not ...:
        reported["input_tokens_details"] = input_tokens_details
    return {"type": kind, "response": {"usage": reported, "output": output or []}}


def has_key(obj: Any, name: str) -> bool:
    if isinstance(obj, dict):
        return name in obj or any(has_key(v, name) for v in obj.values())
    if isinstance(obj, list):
        return any(has_key(item, name) for item in obj)
    return False


def test_openai_adapter_streams_and_reports_usage() -> None:
    client = FakeOpenAI([{"type": "response.created"}, delta("Hel"), delta("lo"), final()])
    assert collect(openai_provider(client)) == [
        TextDelta("Hel"),
        TextDelta("lo"),
        Completed(stop_reason="end", usage=Usage(input_tokens=11, output_tokens=22)),
    ]
    (call,) = client.calls
    assert call == {
        "model": "some-model",
        "instructions": "Be brief.",
        "input": [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "?"},
        ],
        "prompt_cache_options": {"mode": "explicit"},
        "max_output_tokens": 1234,
        "stream": True,
        "store": False,
    }
    (request,) = client.requests
    assert request.headers["authorization"] == "Bearer sk-test"
    assert request.extensions["timeout"]["read"] == 30.0
    assert client.closed is True


def test_openai_temperature_only_when_requested() -> None:
    client = FakeOpenAI([final()])
    request = GenerationRequest(**{**REQUEST.__dict__, "temperature": 0.3})
    collect(openai_provider(client), request)
    assert client.calls[0]["temperature"] == 0.3


def test_openai_reasoning_effort_sent_only_when_set() -> None:
    client = FakeOpenAI([final()])
    request = GenerationRequest(**{**REQUEST.__dict__, "reasoning_effort": "medium"})
    collect(openai_provider(client), request)
    assert client.calls[0]["reasoning"] == {"effort": "medium"}

    without = FakeOpenAI([final()])
    collect(openai_provider(without))  # REQUEST has no effort
    assert "reasoning" not in without.calls[0]


def run_openai_turn(db: Session, user: User, model: str) -> dict[str, Any]:
    """One real prepare_turn/run_turn through the OpenAI adapter with a synthetic answer."""
    server = FakeOpenAI([delta("Hi"), final()])
    registry = FakeRegistry(openai_provider(server))
    config, catalog = get_settings(), get_catalog(get_settings())
    get_ai_settings(db, user, config, catalog).model = model
    db.flush()
    conversation = conversations.create_conversation(db, user)
    turn = prepare_turn(
        db,
        user,
        conversation.id,
        "Hello",
        config=config,
        registry=registry,  # type: ignore[arg-type]
        catalog=catalog,
    )

    async def drain() -> None:
        async for _ in run_turn(turn, lambda: nullcontext(db)):
            pass

    asyncio.run(drain())
    (call,) = server.calls
    return call


def test_luna_turn_sends_the_catalog_effort(db: Session, user: User) -> None:
    call = run_openai_turn(db, user, "gpt-6-luna")
    assert call["model"] == "gpt-6-luna"
    assert call["reasoning"] == {"effort": "medium"}


def test_model_without_a_default_effort_sends_none(db: Session, user: User) -> None:
    # gpt-6.3-astra's documentation lists efforts but states no default: nothing is sent.
    call = run_openai_turn(db, user, "gpt-6.3-astra")
    assert call["model"] == "gpt-6.3-astra"
    assert "reasoning" not in call


def test_openai_incomplete_refusal_and_missing_usage() -> None:
    cut = collect(openai_provider(FakeOpenAI([delta("a"), final("response.incomplete")])))
    assert cut[-1] == Completed(stop_reason="max_tokens", usage=Usage(11, 22))

    refused = collect(
        openai_provider(
            FakeOpenAI([delta("I cannot", "response.refusal.delta"), final()]),
        )
    )
    assert refused[0] == TextDelta("I cannot")
    assert isinstance(refused[-1], Completed) and refused[-1].stop_reason == "refusal"

    silent = collect(openai_provider(FakeOpenAI([final(usage=None)])))
    assert silent == [Completed(stop_reason="end", usage=None)]  # never invented


@pytest.mark.parametrize(
    "events",
    [
        [delta("x"), {"type": "response.failed", "response": {"error": {"code": "x"}}}],
        [{"type": "error", "code": "server_error", "message": "boom"}],
        [{"error": {"message": "boom"}}],
        [delta("x"), {"type": "response.completed"}],
        [final(output=[{"type": "function_call"}])],
        [{"type": "response.output_text.delta", "delta": None}],
        [delta("stream just ends")],
    ],
)
def test_openai_broken_streams_raise(events: list[Any]) -> None:
    client = FakeOpenAI(events)
    with pytest.raises(ProviderError) as raised:
        collect(openai_provider(client))
    assert raised.value.kind == "unknown" and client.closed is True
    assert "boom" not in str(raised.value)  # the provider's text is not ours to log


def test_openai_failures_before_and_during_the_answer_are_normalized() -> None:
    with pytest.raises(ProviderError) as before:
        collect(openai_provider(FakeOpenAI([], status=401)))
    assert before.value.kind == "auth" and before.value.provider == "openai"
    with pytest.raises(ProviderError) as during:
        collect(openai_provider(FakeOpenAI([delta("x"), httpx.ReadError("cut")])))
    assert during.value.kind == "unavailable"


# --- shared contract -----------------------------------------------------------------


def test_provider_error_retryable_and_safe_message() -> None:
    error = ProviderError("timeout", "openai", "APITimeoutError")
    assert error.retryable and "APITimeoutError" not in error.message
    assert not ProviderError("auth", "openai").retryable


def test_generate_collects_a_full_response() -> None:
    server = FakeAnthropic(anthropic_stream("Full ", "text"))
    text, completed = asyncio.run(generate(anthropic_provider(server), REQUEST))
    assert text == "Full text" and completed.usage == Usage(10, 20)


def test_registry_only_offers_configured_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "  sk-test  ")
    registry = ProviderRegistry(Settings())
    assert registry.names() == ["anthropic", "openai"]
    assert registry.is_configured("openai") and not registry.is_configured("anthropic")
    assert not registry.is_configured("mistral")
    provider = registry.get("openai")
    assert provider.name == "openai" and registry.get("openai") is provider
    with pytest.raises(ProviderError) as missing:
        registry.get("anthropic")
    assert missing.value.kind == "not_configured"


# --- input token counting --------------------------------------------------


def count(provider: ChatProvider, request: GenerationRequest) -> int:
    return asyncio.run(provider.count_input_tokens(request))


def test_openai_counts_exactly_the_generation_input() -> None:
    server = FakeOpenAI([delta("Hi"), final()], counted={"input_tokens": 42})
    provider = openai_provider(server)
    request = replace(REQUEST, reasoning_effort="medium", temperature=0.5)
    assert count(provider, request) == 42
    assert server.calls == []  # counting made no generation call
    collect(provider, request)
    (counted,), (generated,) = server.counts, server.calls
    # Same model, instructions, input and effort; nothing that only affects the output.
    shared = {"model", "instructions", "input", "reasoning"}
    assert counted == {k: generated[k] for k in shared}
    assert counted["reasoning"] == {"effort": "medium"}


def test_anthropic_counts_exactly_the_generation_input() -> None:
    server = FakeAnthropic(anthropic_stream("Hi"), counted={"input_tokens": 17})
    provider = anthropic_provider(server)
    request = replace(REQUEST, reasoning_effort="high", temperature=0.5)
    assert count(provider, request) == 17
    assert server.calls == []  # counting made no generation call
    (count_req,) = server.requests
    assert count_req.method == "POST"
    assert str(count_req.url) == "https://api.anthropic.com/v1/messages/count_tokens"
    assert count_req.headers["authorization"] == "Bearer sk-ant-test"
    assert count_req.headers["anthropic-version"] == "2026-10-21"
    assert count_req.headers["content-type"] == "application/json"
    assert count_req.extensions["timeout"]["read"] == 30.0
    collect(provider, request)
    (counted,), (generated,) = server.counts, server.calls
    assert counted == {k: v for k, v in generated.items() if k not in ("max_tokens", "stream")}
    assert "max_tokens" not in counted and "stream" not in counted
    # Without an effort in the request, the count carries none either.
    without = FakeAnthropic([], counted={"input_tokens": 5})
    assert count(anthropic_provider(without), REQUEST) == 5
    assert "output_config" not in without.counts[0]


@pytest.mark.parametrize("value", [0, -3, None, "12", 12.0, True, False])
def test_an_invalid_count_is_an_error_never_zero(value: Any) -> None:
    anthropic_ = anthropic_provider(FakeAnthropic([], counted={"input_tokens": value}))
    openai_ = openai_provider(FakeOpenAI([], counted={"input_tokens": value}))
    for provider in (anthropic_, openai_):
        with pytest.raises(ProviderError) as exc:
            count(provider, REQUEST)
        assert exc.value.kind == "unknown"


@pytest.mark.parametrize("answer", [{"object": "response.input_tokens"}, ["not", "an", "object"]])
def test_a_response_without_a_count_is_an_error(answer: Any) -> None:
    for provider in (
        anthropic_provider(FakeAnthropic([], counted=answer)),
        openai_provider(FakeOpenAI([], counted=answer)),
    ):
        with pytest.raises(ProviderError) as exc:
            count(provider, REQUEST)
        assert exc.value.kind == "unknown"


def test_count_errors_are_normalized() -> None:
    anthropic_ = anthropic_provider(FakeAnthropic([], status=429, counted={}))
    openai_ = openai_provider(FakeOpenAI([], status=429, counted={}))
    for provider in (anthropic_, openai_):
        with pytest.raises(ProviderError) as exc:
            count(provider, REQUEST)
        assert exc.value.kind == "rate_limit"


def test_registry_passes_the_retry_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    for retries in (0, 1):
        registry = ProviderRegistry(Settings(), max_retries=retries)
        anthropic_: Any = registry.get("anthropic")
        openai_: Any = registry.get("openai")
        assert anthropic_._http._max_retries == retries
        assert openai_._http._max_retries == retries


# --- context and configuration -------------------------------------------------------


def message(role: str, content: str, status: str = "completed") -> Message:
    return Message(role=role, content=content, status=status)


def test_context_drops_failed_replies_and_merges_roles() -> None:
    history = [
        message("assistant", "stray greeting"),
        message("user", "one"),
        message("assistant", "broken", "error"),
        message("assistant", "half", "interrupted"),
        message("user", "two"),
        message("assistant", "cut", "truncated"),
        message("user", "three"),
    ]
    assert [(m.role, m.content) for m in build_context(history, 10_000)] == [
        ("user", "one\n\ntwo"),
        ("assistant", "cut"),
        ("user", "three"),
    ]
    assert build_context([], 100) == []
    assert "Ada" in system_prompt("Ada") and "the owner" in system_prompt("  ")


def test_context_window_keeps_the_newest_messages() -> None:
    history = [message("user", "a" * 50), message("assistant", "b" * 50), message("user", "c" * 50)]
    assert [m.content[0] for m in build_context(history, 100)] == ["c"]  # must start with a user
    assert [m.content[0] for m in build_context(history, 150)] == ["a", "b", "c"]
    assert len(build_context([message("user", "z" * 500)], 100)) == 1  # newest is never dropped


def test_ai_configuration_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().ai_warning_threshold_list == [50, 80, 100]
    assert Settings().ai_monthly_budget_eur == 10.0
    monkeypatch.setenv("AI_WARNING_THRESHOLDS", "90, 60,60")
    assert Settings().ai_warning_threshold_list == [60, 90]
    for bad in ("half", "0,50", "50,150"):
        monkeypatch.setenv("AI_WARNING_THRESHOLDS", bad)
        with pytest.raises(ValueError):
            Settings()
    monkeypatch.setenv("AI_WARNING_THRESHOLDS", "50")
    for key, value in (("AI_MONTHLY_BUDGET_EUR", "0"), ("AI_MAX_OUTPUT_TOKENS", "10")):
        monkeypatch.setenv(key, value)
        with pytest.raises(ValueError):
            Settings()
        monkeypatch.delenv(key)
    monkeypatch.setenv("AI_DEFAULT_PROVIDER", "mistral")
    with pytest.raises(ValueError):
        Settings()


# --- tools ---------------------------------------------------------------

TOOL = ToolSpec("list_tasks", "List tasks.", {"type": "object", "properties": {}})


def function_call(
    call_id: str = "call_1", name: str = "list_tasks", args: str = "{}"
) -> dict[str, Any]:
    return {"type": "function_call", "call_id": call_id, "name": name, "arguments": args}


def test_openai_offers_tools_and_returns_the_calls_with_the_items_to_resend() -> None:
    reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "blob", "new_field": [1]}
    call = function_call(args='{"open_only":true}')
    client = FakeOpenAI([final(output=[reasoning, call])])
    request = replace(REQUEST, tools=(TOOL,), reasoning_effort="medium")
    events = collect(openai_provider(client), request)

    assert events == [
        Completed(
            stop_reason="tool_calls",
            usage=Usage(11, 22),
            tool_calls=(ToolCall("call_1", "list_tasks", '{"open_only":true}'),),
            continuation=(reasoning, call),  # reasoning travels with its call, unchanged
        )
    ]
    (sent,) = client.calls
    # Responses tools are flat (not nested under "function"); not strict, see the adapter.
    assert sent["tools"] == [
        {
            "type": "function",
            "name": "list_tasks",
            "description": "List tasks.",
            "parameters": {"type": "object", "properties": {}},
            "strict": False,
        }
    ]
    assert sent["tool_choice"] == "auto"
    # Nothing is stored at OpenAI, so the reasoning must come back encrypted.
    assert sent["include"] == ["reasoning.encrypted_content"]


def test_openai_tool_options_only_when_they_apply() -> None:
    def sent(request: GenerationRequest) -> dict[str, Any]:
        client = FakeOpenAI([final()])
        collect(openai_provider(client), request)
        return client.calls[0]

    plain = sent(REQUEST)
    assert not {"tools", "tool_choice", "include"} & plain.keys()  # chat without tools unchanged
    no_effort = sent(replace(REQUEST, tools=(TOOL,)))
    assert "tools" in no_effort and "include" not in no_effort
    last = sent(replace(REQUEST, tools=(TOOL,), allow_tool_calls=False))
    assert last["tool_choice"] == "none"  # the last call of a turn must answer in text


def test_openai_resends_earlier_calls_and_their_results_after_the_conversation() -> None:
    item = function_call()
    round_ = ToolRound(items=(item,), results=(ToolResult("call_1", '{"total":0}'),))
    client = FakeOpenAI([final()])
    collect(
        openai_provider(client),
        replace(REQUEST, tools=(TOOL,), tool_rounds=(round_,)),
    )
    sent = client.calls[0]["input"]
    assert sent[:3] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "?"},
    ]
    assert sent[3] == item
    assert sent[4] == {"type": "function_call_output", "call_id": "call_1", "output": '{"total":0}'}


def test_openai_tool_calls_never_hide_a_refusal_or_a_cut_off_reply() -> None:
    calls = [function_call()]
    refused = collect(
        openai_provider(
            FakeOpenAI([delta("No", "response.refusal.delta"), final(output=calls)]),
        )
    )
    assert refused[-1].stop_reason == "refusal" and refused[-1].tool_calls == ()  # type: ignore[union-attr]
    cut = collect(openai_provider(FakeOpenAI([final("response.incomplete", output=calls)])))
    assert cut[-1].stop_reason == "max_tokens" and cut[-1].continuation == ()  # type: ignore[union-attr]
    plain = collect(openai_provider(FakeOpenAI([final(output=[])])))
    assert plain[-1] == Completed(stop_reason="end", usage=Usage(11, 22))


def test_openai_counts_the_tools_it_will_send() -> None:
    server = FakeOpenAI([final()], counted={"input_tokens": 42})
    provider = openai_provider(server)
    request = replace(REQUEST, tools=(TOOL,), reasoning_effort="medium")
    assert count(provider, request) == 42
    collect(provider, request)
    (counted,), (generated,) = server.counts, server.calls
    shared = {"model", "instructions", "input", "reasoning", "tools", "tool_choice"}
    assert counted == {k: generated[k] for k in shared}
    assert "include" not in counted  # an output option, not part of the input


THINKING_BLOCK = {"type": "thinking", "thinking": "", "signature": "sig"}
TOOL_USE_BLOCK = {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {"q": "ñ"}}


def test_anthropic_offers_tools_and_returns_the_calls_with_the_blocks_to_resend() -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "thinking", "thinking": ""}),
            anthropic_block_delta(0, {"type": "signature_delta", "signature": "sig"}),
            anthropic_block_stop(0),
            anthropic_block_start(1, {"type": "text", "text": ""}),
            anthropic_block_delta(1, {"type": "text_delta", "text": "Let me look."}),
            anthropic_block_stop(1),
            anthropic_block_start(
                2, {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {}}
            ),
            anthropic_block_delta(2, {"type": "input_json_delta", "partial_json": '{"q": "ñ"}'}),
            anthropic_block_stop(2),
            anthropic_message_delta("tool_use"),
            anthropic_message_stop(),
        ]
    )
    events = collect(anthropic_provider(server), replace(REQUEST, tools=(TOOL,)))
    assert events[:-1] == [TextDelta("Let me look.")]
    completed = events[-1]
    assert isinstance(completed, Completed) and completed.stop_reason == "tool_calls"
    (call,) = completed.tool_calls
    assert (call.call_id, call.name) == ("toolu_1", "list_tasks")
    assert json.loads(call.arguments) == {"q": "ñ"}
    # Thinking, text and tool_use blocks travel back in order as plain dicts.
    assert completed.continuation == (
        THINKING_BLOCK,
        {"type": "text", "text": "Let me look."},
        TOOL_USE_BLOCK,
    )
    assert server.calls[0]["tools"] == [
        {
            "name": "list_tasks",
            "description": "List tasks.",
            "input_schema": {"type": "object", "properties": {}},
        }
    ]
    assert server.calls[0]["tool_choice"] == {"type": "auto"}


def test_anthropic_resends_each_round_and_counts_the_same_input() -> None:
    server = FakeAnthropic(anthropic_stream("Hi"), counted={"input_tokens": 5})
    provider = anthropic_provider(server)
    round_ = ToolRound(
        items=(THINKING_BLOCK, TOOL_USE_BLOCK),
        results=(ToolResult("toolu_1", "a"), ToolResult("toolu_2", "b")),
    )
    request = replace(REQUEST, tools=(TOOL,), tool_rounds=(round_,), allow_tool_calls=False)
    collect(provider, request)
    assert count(provider, request) == 5
    (sent,), (counted,) = server.calls, server.counts
    assert sent["messages"][-2:] == [
        {"role": "assistant", "content": [THINKING_BLOCK, TOOL_USE_BLOCK]},
        {
            "role": "user",  # every result of the round in one message
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "a"},
                {"type": "tool_result", "tool_use_id": "toolu_2", "content": "b"},
            ],
        },
    ]
    assert sent["tool_choice"] == {"type": "none"}  # the last call must answer in text
    assert counted == {k: v for k, v in sent.items() if k not in ("max_tokens", "stream")}


def test_anthropic_never_runs_a_call_cut_off_by_the_output_limit() -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(),
            anthropic_block_start(
                0, {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {}}
            ),
            # Half-written JSON when max_tokens hits must not raise.
            anthropic_block_delta(0, {"type": "input_json_delta", "partial_json": '{"q": "half'}),
            anthropic_block_stop(0),
            anthropic_message_delta("max_tokens"),
            anthropic_message_stop(),
        ]
    )
    (completed,) = collect(anthropic_provider(server), replace(REQUEST, tools=(TOOL,)))
    assert isinstance(completed, Completed) and completed.stop_reason == "max_tokens"
    assert completed.tool_calls == () and completed.continuation == ()


# --- prompt caching ------------------------------------------------------------------


def test_usage_and_request_cache_defaults() -> None:
    plain = Usage(10, 20)
    assert (plain.input_tokens, plain.output_tokens) == (10, 20)
    assert (plain.cache_read_tokens, plain.cache_write_tokens) == (0, 0)

    cached = Usage(100, 20, cache_read_tokens=30, cache_write_tokens=40)
    assert cached == Usage(100, 20, 30, 40)
    assert REQUEST.cache is False
    assert replace(REQUEST, cache=True).cache is True


def test_openai_cache_true_sends_developer_breakpoint_and_implicit_mode() -> None:
    item = function_call()
    round_ = ToolRound(items=(item,), results=(ToolResult("call_1", '{"total":0}'),))
    server = FakeOpenAI([final()], counted={"input_tokens": 55})
    provider = openai_provider(server)
    request = replace(
        REQUEST,
        cache=True,
        tools=(TOOL,),
        tool_rounds=(round_,),
        reasoning_effort="medium",
    )

    collect(provider, request)
    assert count(provider, request) == 55
    (sent,), (counted,) = server.calls, server.counts

    assert sent["prompt_cache_options"] == {"mode": "implicit"}
    assert "instructions" not in sent
    assert sent["input"][0] == {
        "role": "developer",
        "content": [
            {
                "type": "input_text",
                "text": REQUEST.system,
                "prompt_cache_breakpoint": {"mode": "explicit"},
            }
        ],
    }
    assert sent["input"][1:4] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "?"},
    ]
    assert sent["input"][4:] == [
        item,
        {"type": "function_call_output", "call_id": "call_1", "output": '{"total":0}'},
    ]
    assert not has_key(sent, "ttl") and not has_key(sent, "prompt_cache_key")
    assert not has_key(sent["input"][1:], "prompt_cache_breakpoint")
    assert not has_key(sent["tools"], "prompt_cache_breakpoint")

    assert "prompt_cache_options" not in counted and "instructions" not in counted
    assert not has_key(counted, "ttl") and not has_key(counted, "prompt_cache_key")
    shared = {"model", "input", "reasoning", "tools", "tool_choice"}
    assert counted == {k: sent[k] for k in shared}


def test_openai_keeps_what_goes_with_a_message_out_of_the_cached_part() -> None:
    server = FakeOpenAI([final()])
    provider = openai_provider(server)
    asked = replace(REQUEST.messages[-1], aside="Related")
    request = replace(REQUEST, messages=(*REQUEST.messages[:-1], asked))

    collect(provider, replace(request, cache=True))
    collect(provider, replace(request, cache=False))
    cached, plain = (sent["input"][-1] for sent in server.calls)
    text = {"type": "input_text", "text": "?"}
    aside = {"type": "input_text", "text": "Related"}
    assert plain == {"role": "user", "content": [text, aside]}
    text["prompt_cache_breakpoint"] = {"mode": "explicit"}  # type: ignore[assignment]
    assert cached == {"role": "user", "content": [text, aside]}


def test_openai_cache_false_uses_explicit_mode_without_breakpoints() -> None:
    server = FakeOpenAI([final()], counted={"input_tokens": 25})
    provider = openai_provider(server)
    request = replace(REQUEST, cache=False, tools=(TOOL,))

    collect(provider, request)
    assert count(provider, request) == 25
    (sent,), (counted,) = server.calls, server.counts

    assert sent["prompt_cache_options"] == {"mode": "explicit"}
    assert sent["instructions"] == REQUEST.system
    assert sent["input"] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "?"},
    ]
    for body in (sent, counted):
        assert not has_key(body, "prompt_cache_breakpoint")
        assert not has_key(body, "ttl") and not has_key(body, "prompt_cache_key")
    assert "prompt_cache_options" not in counted
    shared = {"model", "instructions", "input", "tools", "tool_choice"}
    assert counted == {k: sent[k] for k in shared}


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        ({"cached_tokens": 60, "cache_write_tokens": 15}, (100, 22, 60, 15)),
        ({"cached_tokens": 60, "cache_write_tokens": 40}, (100, 22, 60, 40)),
        ({"cached_tokens": 25}, (100, 22, 25, 0)),
        ({"cache_write_tokens": 15}, (100, 22, 0, 15)),
        ({"cached_tokens": None, "cache_write_tokens": None}, (100, 22, 0, 0)),
        ({}, (100, 22, 0, 0)),
        (None, (100, 22, 0, 0)),
        (..., (100, 22, 0, 0)),
    ],
)
def test_openai_usage_parses_cache_counts(
    details: Any, expected: tuple[int, int, int, int]
) -> None:
    for use_cache in (False, True):
        server = FakeOpenAI([final(usage=(100, 22), input_tokens_details=details)])
        (completed,) = collect(openai_provider(server), replace(REQUEST, cache=use_cache))
        inp, out, read, write = expected
        assert completed == Completed(
            stop_reason="end",
            usage=Usage(inp, out, cache_read_tokens=read, cache_write_tokens=write),
        )


@pytest.mark.parametrize("usage", [("10", 5), (10, None), (-1, 5), (10, -5), (True, 5)])
def test_openai_malformed_token_counts_raise_unknown(usage: Any) -> None:
    server = FakeOpenAI([delta("Hi"), final(usage=usage)])
    with pytest.raises(ProviderError) as error:
        collect(openai_provider(server), REQUEST)
    assert error.value.kind == "unknown"


@pytest.mark.parametrize(
    "details",
    [
        {"cached_tokens": "3"},
        {"cached_tokens": True},
        {"cached_tokens": False},
        {"cached_tokens": 1.5},
        {"cached_tokens": -1},
        {"cache_write_tokens": "3"},
        {"cache_write_tokens": True},
        {"cache_write_tokens": False},
        {"cache_write_tokens": 1.5},
        {"cache_write_tokens": -1},
        "bad",
        [1],
        42,
        {"cached_tokens": 11, "cache_write_tokens": 0},
        {"cached_tokens": 0, "cache_write_tokens": 11},
        {"cached_tokens": 6, "cache_write_tokens": 5},
    ],
)
def test_openai_malformed_cache_counts_raise_unknown_without_completed(details: Any) -> None:
    server = FakeOpenAI([delta("Hi"), final(usage=(10, 5), input_tokens_details=details)])
    seen: list[StreamEvent] = []

    async def run() -> None:
        async for event in openai_provider(server).stream(REQUEST):
            seen.append(event)

    with pytest.raises(ProviderError) as raised:
        asyncio.run(run())
    assert raised.value.kind == "unknown" and raised.value.provider == "openai"
    assert not any(isinstance(event, Completed) for event in seen)
    assert server.closed is True
