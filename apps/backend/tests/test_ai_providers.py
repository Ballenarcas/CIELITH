"""Provider adapters against synthetic answers, plus context and configuration units."""

import asyncio
import inspect
import json
from collections.abc import AsyncIterator
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import anthropic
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
    normalize_sdk_error,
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


def bare(cls: type[Exception]) -> Exception:
    """An SDK exception without its HTTP plumbing: only its class matters for mapping."""
    return cls.__new__(cls)


async def _aiter(items: list[Any]) -> AsyncIterator[Any]:
    for item in items:
        if isinstance(item, Exception):
            raise item
        yield item


# --- Anthropic -----------------------------------------------------------------------


class FakeAnthropicStream:
    def __init__(self, chunks: list[Any], final: Any) -> None:
        self.text_stream = _aiter(chunks)
        self._final = final

    async def __aenter__(self) -> "FakeAnthropicStream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get_final_message(self) -> Any:
        return self._final


class FakeAnthropicClient:
    def __init__(self, chunks: list[Any], final: Any = None, open_error: Exception | None = None):
        self.calls: list[dict[str, Any]] = []
        self._chunks, self._final, self._open_error = chunks, final, open_error
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **params: Any) -> FakeAnthropicStream:
        self.calls.append(params)
        if self._open_error:
            raise self._open_error
        return FakeAnthropicStream(self._chunks, self._final)


def anthropic_final(stop: str = "end_turn", **usage: int) -> Any:
    return SimpleNamespace(
        stop_reason=stop,
        usage=SimpleNamespace(
            input_tokens=usage.get("input", 10),
            output_tokens=usage.get("output", 20),
            cache_creation_input_tokens=usage.get("cache_write"),
            cache_read_input_tokens=usage.get("cache_read"),
        ),
    )


ANTHROPIC_PAYLOAD = {
    "model": "some-model",
    "max_tokens": 1234,
    "system": "Be brief.",
    "messages": [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "?"},
    ],
    "timeout": 30.0,
}
# The Claude effort values. The catalog validates them, not the adapter.
ANTHROPIC_EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def with_effort(effort: str | None) -> GenerationRequest:
    return replace(REQUEST, reasoning_effort=effort)


def test_anthropic_adapter_streams_and_reports_usage() -> None:
    client = FakeAnthropicClient(["Hel", "lo"], anthropic_final(input=7, output=9, cache_read=3))
    provider = AnthropicProvider("unused", client=client)

    assert collect(provider, with_effort("low")) == [
        TextDelta("Hel"),
        TextDelta("lo"),
        Completed(stop_reason="end", usage=Usage(input_tokens=10, output_tokens=9)),
    ]
    (call,) = client.calls
    # Exactly these fields: the effort goes in output_config, never as a top-level
    # `reasoning`; sampling and thinking parameters are rejected by current Claude models.
    assert call == {**ANTHROPIC_PAYLOAD, "output_config": {"effort": "low"}}


@pytest.mark.parametrize("effort", ANTHROPIC_EFFORTS)
def test_anthropic_sends_the_request_effort_as_output_config(effort: str) -> None:
    client = FakeAnthropicClient([], anthropic_final())
    collect(AnthropicProvider("unused", client=client), with_effort(effort))
    assert client.calls == [{**ANTHROPIC_PAYLOAD, "output_config": {"effort": effort}}]


def test_anthropic_without_an_effort_sends_no_output_config() -> None:
    # No hidden default: REQUEST leaves reasoning_effort unset, and an explicit None is
    # the same. Neither the adapter nor its constructor has an effort of its own.
    assert REQUEST.reasoning_effort is None
    for request in (REQUEST, with_effort(None)):
        client = FakeAnthropicClient([], anthropic_final())
        collect(AnthropicProvider("unused", client=client), request)
        assert client.calls == [ANTHROPIC_PAYLOAD]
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
    provider = ProviderRegistry(settings).get("anthropic")
    assert isinstance(provider, AnthropicProvider)
    client = FakeAnthropicClient([], anthropic_final())
    provider._client = client  # the real SDK client is never called
    collect(provider, with_effort(None))
    collect(provider, with_effort("medium"))
    assert client.calls == [
        ANTHROPIC_PAYLOAD,  # no effort requested: none sent, not "max"
        {**ANTHROPIC_PAYLOAD, "output_config": {"effort": "medium"}},  # not replaced by "max"
    ]


@pytest.mark.parametrize(
    ("stop", "expected"), [("max_tokens", "max_tokens"), ("refusal", "refusal"), (None, "end")]
)
def test_anthropic_stop_reasons(stop: str | None, expected: str) -> None:
    client = FakeAnthropicClient([], anthropic_final(stop))  # type: ignore[arg-type]
    provider = AnthropicProvider("unused", client=client)
    (completed,) = collect(provider)
    assert isinstance(completed, Completed) and completed.stop_reason == expected
    assert "output_config" not in client.calls[0]  # no effort configured, none sent


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (anthropic.AuthenticationError, "auth"),
        (anthropic.PermissionDeniedError, "auth"),
        (anthropic.RateLimitError, "rate_limit"),
        (anthropic.NotFoundError, "invalid_request"),
        (anthropic.BadRequestError, "invalid_request"),
        (anthropic.APITimeoutError, "timeout"),
        (anthropic.APIConnectionError, "unavailable"),
    ],
)
def test_anthropic_errors_are_normalized(error: type[Exception], kind: str) -> None:
    failing = FakeAnthropicClient([], open_error=bare(error))
    with pytest.raises(ProviderError) as before:
        collect(AnthropicProvider("unused", client=failing), with_effort("high"))
    assert before.value.kind == kind and before.value.provider == "anthropic"
    # The request reached the SDK with the request's effort; the error is still normalized.
    assert failing.calls == [{**ANTHROPIC_PAYLOAD, "output_config": {"effort": "high"}}]

    midway = AnthropicProvider("unused", client=FakeAnthropicClient(["partial", bare(error)]))
    with pytest.raises(ProviderError) as during:
        collect(midway)
    assert during.value.kind == kind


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
) -> dict[str, Any]:
    reported = {"input_tokens": usage[0], "output_tokens": usage[1]} if usage else None
    return {"type": kind, "response": {"usage": reported, "output": output or []}}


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


def test_status_errors_map_by_status_code() -> None:
    def status_error(code: int) -> Exception:
        exc = bare(anthropic.APIStatusError)
        exc.status_code = code  # type: ignore[attr-defined]
        return exc

    assert normalize_sdk_error(anthropic, "anthropic", status_error(529)).kind == "unavailable"
    assert normalize_sdk_error(anthropic, "anthropic", status_error(402)).kind == "rate_limit"
    assert normalize_sdk_error(anthropic, "anthropic", status_error(418)).kind == "unknown"
    assert normalize_sdk_error(anthropic, "anthropic", RuntimeError("x")).kind == "unknown"
    error = ProviderError("timeout", "openai", "APITimeoutError")
    assert error.retryable and "APITimeoutError" not in error.message
    assert not ProviderError("auth", "openai").retryable


def test_generate_collects_a_full_response() -> None:
    client = FakeAnthropicClient(["Full ", "text"], anthropic_final())
    text, completed = asyncio.run(generate(AnthropicProvider("unused", client=client), REQUEST))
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


class Counter:
    """A fake SDK token counter: records its arguments and returns a scripted result."""

    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._result, self._error = result, error

    async def __call__(self, **params: Any) -> Any:
        self.calls.append(params)
        if self._error:
            raise self._error
        return self._result


def count(provider: ChatProvider, request: GenerationRequest) -> int:
    return asyncio.run(provider.count_input_tokens(request))


def anthropic_with_counter(counter: Counter) -> tuple[AnthropicProvider, FakeAnthropicClient]:
    client = FakeAnthropicClient(["Hi"], anthropic_final())
    client.messages.count_tokens = counter
    return AnthropicProvider("unused", client=client), client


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
    counter = Counter(SimpleNamespace(input_tokens=17))
    provider, client = anthropic_with_counter(counter)
    request = with_effort("high")
    assert count(provider, request) == 17
    collect(provider, request)
    (counted,), (generated,) = counter.calls, client.calls
    shared = {"model", "system", "messages", "output_config"}
    assert counted == {**{k: generated[k] for k in shared}, "timeout": 30.0}
    # Without an effort in the request, the count carries none either.
    without = Counter(SimpleNamespace(input_tokens=5))
    count(anthropic_with_counter(without)[0], REQUEST)
    assert "output_config" not in without.calls[0]


@pytest.mark.parametrize("value", [0, -3, None, "12", 12.0, True])
def test_an_invalid_count_is_an_error_never_zero(value: Any) -> None:
    anthropic_, _ = anthropic_with_counter(Counter(SimpleNamespace(input_tokens=value)))
    openai_ = openai_provider(FakeOpenAI([], counted={"input_tokens": value}))
    for provider in (anthropic_, openai_):
        with pytest.raises(ProviderError) as exc:
            count(provider, REQUEST)
        assert exc.value.kind == "unknown"


@pytest.mark.parametrize("answer", [{"object": "response.input_tokens"}, ["not", "an", "object"]])
def test_a_response_without_a_count_is_an_error(answer: Any) -> None:
    with pytest.raises(ProviderError):
        count(openai_provider(FakeOpenAI([], counted=answer)), REQUEST)


def test_count_errors_are_normalized() -> None:
    anthropic_, _ = anthropic_with_counter(Counter(error=bare(anthropic.RateLimitError)))
    openai_ = openai_provider(FakeOpenAI([], status=429, counted={}))
    for provider in (anthropic_, openai_):
        with pytest.raises(ProviderError) as exc:
            count(provider, REQUEST)
        assert exc.value.kind == "rate_limit"


def test_an_sdk_client_without_a_counter_is_an_error() -> None:
    provider = AnthropicProvider("unused", client=FakeAnthropicClient([]))
    with pytest.raises(ProviderError, match="no input token counter"):
        count(provider, REQUEST)


def test_registry_passes_the_retry_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    for retries in (0, 1):
        registry = ProviderRegistry(Settings(), max_retries=retries)
        anthropic_: Any = registry.get("anthropic")
        openai_: Any = registry.get("openai")
        assert anthropic_._client.max_retries == retries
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


def anthropic_final_with(content: list[Any], stop: str = "tool_use") -> Any:
    message = anthropic_final(stop)
    message.content = content
    return message


THINKING = SimpleNamespace(type="thinking", thinking="", signature="sig")
TOOL_USE = SimpleNamespace(type="tool_use", id="toolu_1", name="list_tasks", input={"q": "ñ"})


def test_anthropic_offers_tools_and_returns_the_calls_with_the_blocks_to_resend() -> None:
    client = FakeAnthropicClient(["Let me look."], anthropic_final_with([THINKING, TOOL_USE]))
    events = collect(AnthropicProvider("unused", client=client), replace(REQUEST, tools=(TOOL,)))
    completed = events[-1]
    assert isinstance(completed, Completed) and completed.stop_reason == "tool_calls"
    (call,) = completed.tool_calls
    assert (call.call_id, call.name) == ("toolu_1", "list_tasks")
    assert json.loads(call.arguments) == {"q": "ñ"}
    assert completed.continuation == (THINKING, TOOL_USE)  # thinking goes back unchanged
    assert client.calls[0]["tools"] == [
        {
            "name": "list_tasks",
            "description": "List tasks.",
            "input_schema": {"type": "object", "properties": {}},
        }
    ]
    assert client.calls[0]["tool_choice"] == {"type": "auto"}


def test_anthropic_resends_each_round_and_counts_the_same_input() -> None:
    counter = Counter(SimpleNamespace(input_tokens=5))
    provider, client = anthropic_with_counter(counter)
    round_ = ToolRound(
        items=(THINKING, TOOL_USE), results=(ToolResult("toolu_1", "a"), ToolResult("toolu_2", "b"))
    )
    request = replace(REQUEST, tools=(TOOL,), tool_rounds=(round_,), allow_tool_calls=False)
    collect(provider, request)
    assert count(provider, request) == 5
    (sent,), (counted,) = client.calls, counter.calls
    assert sent["messages"][-2:] == [
        {"role": "assistant", "content": [THINKING, TOOL_USE]},
        {
            "role": "user",  # every result of the round in one message
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "a"},
                {"type": "tool_result", "tool_use_id": "toolu_2", "content": "b"},
            ],
        },
    ]
    assert sent["tool_choice"] == {"type": "none"}  # the last call must answer in text
    assert counted == {k: v for k, v in sent.items() if k != "max_tokens"}


def test_anthropic_never_runs_a_call_cut_off_by_the_output_limit() -> None:
    client = FakeAnthropicClient([], anthropic_final_with([TOOL_USE], stop="max_tokens"))
    (completed,) = collect(
        AnthropicProvider("unused", client=client), replace(REQUEST, tools=(TOOL,))
    )
    assert isinstance(completed, Completed) and completed.stop_reason == "max_tokens"
    assert completed.tool_calls == () and completed.continuation == ()
