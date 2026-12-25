"""Contract tests for the raw-HTTP Anthropic provider adapter."""

import asyncio
import inspect
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.base import (
    Completed,
    ProviderError,
    StreamEvent,
    TextDelta,
    ToolResult,
    ToolRound,
    Usage,
)
from app.ai.providers.transport import ProviderTransport
from tests.test_ai_providers import (
    ANTHROPIC_PAYLOAD,
    REQUEST,
    THINKING_BLOCK,
    TOOL,
    TOOL_USE_BLOCK,
    FakeAnthropic,
    anthropic_block_delta,
    anthropic_block_start,
    anthropic_block_stop,
    anthropic_message_delta,
    anthropic_message_start,
    anthropic_message_stop,
    anthropic_provider,
    anthropic_stream,
    collect,
    count,
    has_key,
)


def test_constructor_defaults_and_signature() -> None:
    params = inspect.signature(AnthropicProvider).parameters
    assert list(params) == ["api_key", "max_retries", "transport"]
    assert params["max_retries"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["max_retries"].default == 1
    assert params["transport"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["transport"].default is None

    provider = AnthropicProvider("sk-ant-test")
    assert provider.name == "anthropic"
    assert isinstance(provider._http, ProviderTransport)
    assert provider._http._max_retries == 1


def test_request_omits_temperature_thinking_reasoning_and_timeout() -> None:
    for effort, extra in ((None, {}), ("high", {"output_config": {"effort": "high"}})):
        server = FakeAnthropic(anthropic_stream())
        request = replace(REQUEST, temperature=0.3, reasoning_effort=effort, allow_tool_calls=False)
        collect(anthropic_provider(server), request)
        (sent,) = server.calls
        assert sent == {**ANTHROPIC_PAYLOAD, **extra}
        assert not {
            "temperature",
            "thinking",
            "reasoning",
            "timeout",
            "tools",
            "tool_choice",
        } & set(sent)


def test_stream_ignores_pings_unknown_events_and_deltas_and_hides_thinking() -> None:
    server = FakeAnthropic(
        [
            {"type": "ping"},
            {"type": "future_event", "payload": {"x": 1}},
            anthropic_message_start(input_tokens=8, output_tokens=1),
            anthropic_block_start(0, {"type": "thinking", "thinking": ""}),
            anthropic_block_delta(0, {"type": "thinking_delta", "thinking": "hidden thought"}),
            anthropic_block_delta(0, {"type": "signature_delta", "signature": "sig_1"}),
            anthropic_block_stop(0),
            anthropic_block_start(1, {"type": "redacted_thinking", "data": "opaque"}),
            anthropic_block_stop(1),
            {"type": "ping"},
            anthropic_block_start(2, {"type": "text", "text": ""}),
            anthropic_block_delta(2, {"type": "text_delta", "text": "Hello "}),
            anthropic_block_delta(2, {"type": "citations_delta", "citation": {"text": "ignored"}}),
            anthropic_block_delta(2, {"type": "text_delta", "text": "world"}),
            anthropic_block_stop(2),
            anthropic_message_delta("end_turn", output_tokens=12),
            anthropic_message_stop(),
        ]
    )
    events = collect(anthropic_provider(server))
    assert events == [
        TextDelta("Hello "),
        TextDelta("world"),
        Completed(stop_reason="end", usage=Usage(input_tokens=8, output_tokens=12)),
    ]
    assert server.closed is True


@pytest.mark.parametrize(
    ("start_usage", "delta_usage", "expected"),
    [
        # Cache fields omitted in both; message_delta replaces output_tokens.
        ({"input_tokens": 10, "output_tokens": 2}, {"output_tokens": 15}, (10, 15, 0, 0)),
        # Cache fields from message_start are summed into input_tokens when delta omits them.
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 1,
            },
            {"output_tokens": 9},
            (60, 9, 30, 20),
        ),
        # Null cache fields count as zero.
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": None,
                "cache_read_input_tokens": None,
                "output_tokens": 1,
            },
            {"output_tokens": 5},
            (10, 5, 0, 0),
        ),
        # Null counts in message_delta keep message_start; non-null counts replace earlier ones.
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 1,
            },
            {
                "input_tokens": None,
                "cache_creation_input_tokens": None,
                "cache_read_input_tokens": 50,
                "output_tokens": 25,
            },
            (80, 25, 50, 20),
        ),
        # Explicit zero or updated write count in message_delta replaces message_start.
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 1,
            },
            {
                "input_tokens": 100,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 5,
                "output_tokens": 40,
            },
            (105, 40, 5, 0),
        ),
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 5,
                "output_tokens": 1,
            },
            {
                "cache_creation_input_tokens": 25,
                "cache_read_input_tokens": 15,
                "output_tokens": 12,
            },
            (50, 12, 15, 25),
        ),
        # Null usage on message_delta keeps message_start counts.
        (
            {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 4,
            },
            None,
            (60, 4, 30, 20),
        ),
    ],
)
def test_usage_merges_message_start_and_message_delta(
    start_usage: dict[str, Any],
    delta_usage: dict[str, Any] | None,
    expected: tuple[int, int, int, int],
) -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(usage=start_usage),
            anthropic_message_delta("end_turn", usage=delta_usage),
            anthropic_message_stop(),
        ]
    )
    (completed,) = collect(anthropic_provider(server))
    inp, out, read, write = expected
    assert isinstance(completed, Completed)
    assert completed.usage == Usage(inp, out, cache_read_tokens=read, cache_write_tokens=write)


def test_tool_input_json_fragments_empty_inputs_and_multiple_indices() -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            anthropic_block_start(
                1, {"type": "tool_use", "id": "toolu_1", "name": "search", "input": {}}
            ),
            anthropic_block_start(
                2, {"type": "tool_use", "id": "toolu_2", "name": "list_tasks", "input": {}}
            ),
            anthropic_block_start(
                3, {"type": "tool_use", "id": "toolu_3", "name": "ping_tool", "input": {}}
            ),
            # Interleaved deltas across indices prove blocks are separated by index.
            anthropic_block_delta(1, {"type": "input_json_delta", "partial_json": '{"q": "caf'}),
            anthropic_block_delta(0, {"type": "text_delta", "text": "Checking."}),
            anthropic_block_delta(3, {"type": "input_json_delta", "partial_json": ""}),
            anthropic_block_delta(
                1, {"type": "input_json_delta", "partial_json": 'é ñ €", "n": 2}'}
            ),
            anthropic_block_delta(3, {"type": "input_json_delta", "partial_json": ""}),
            anthropic_block_stop(0),
            anthropic_block_stop(1),
            anthropic_block_stop(2),
            anthropic_block_stop(3),
            anthropic_message_delta("tool_use"),
            anthropic_message_stop(),
        ]
    )
    events = collect(anthropic_provider(server), replace(REQUEST, tools=(TOOL,)))
    assert events[:-1] == [TextDelta("Checking.")]
    completed = events[-1]
    assert isinstance(completed, Completed) and completed.stop_reason == "tool_calls"
    assert [(c.call_id, c.name) for c in completed.tool_calls] == [
        ("toolu_1", "search"),
        ("toolu_2", "list_tasks"),
        ("toolu_3", "ping_tool"),
    ]
    assert [json.loads(c.arguments) for c in completed.tool_calls] == [
        {"q": "café ñ €", "n": 2},
        {},
        {},
    ]


def test_two_round_tool_continuation_preserves_all_blocks_and_unknown_fields() -> None:
    round_1_events: list[dict[str, Any]] = [
        anthropic_message_start(input_tokens=15, output_tokens=1),
        anthropic_block_start(0, {"type": "thinking", "thinking": "", "extra_thinking": "keep"}),
        anthropic_block_delta(0, {"type": "thinking_delta", "thinking": "Let me "}),
        anthropic_block_delta(0, {"type": "thinking_delta", "thinking": "think."}),
        anthropic_block_delta(0, {"type": "signature_delta", "signature": "sig_xyz"}),
        anthropic_block_stop(0),
        anthropic_block_start(
            1, {"type": "redacted_thinking", "data": "EqoBCgIYAhIM", "extra_redacted": 42}
        ),
        anthropic_block_stop(1),
        anthropic_block_start(2, {"type": "text", "text": "", "citations": [{"id": "c1"}]}),
        anthropic_block_delta(2, {"type": "text_delta", "text": "Looking "}),
        anthropic_block_delta(2, {"type": "text_delta", "text": "up."}),
        anthropic_block_stop(2),
        anthropic_block_start(
            3,
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "list_tasks",
                "input": {},
                "caller": {"type": "direct"},
            },
        ),
        anthropic_block_delta(3, {"type": "input_json_delta", "partial_json": '{"q": '}),
        anthropic_block_delta(3, {"type": "input_json_delta", "partial_json": '"ñ"}'}),
        anthropic_block_stop(3),
        anthropic_block_start(
            4, {"type": "tool_use", "id": "toolu_2", "name": "list_tasks", "input": {}}
        ),
        anthropic_block_stop(4),
        anthropic_message_delta("tool_use", output_tokens=30),
        anthropic_message_stop(),
    ]
    round_2_events = anthropic_stream("All done.", input_tokens=40, output_tokens=8)
    server = FakeAnthropic(scripts=[round_1_events, round_2_events], counted={"input_tokens": 40})
    provider = anthropic_provider(server)

    events_1 = collect(provider, replace(REQUEST, tools=(TOOL,)))
    assert events_1[:-1] == [TextDelta("Looking "), TextDelta("up.")]
    completed_1 = events_1[-1]
    assert isinstance(completed_1, Completed) and completed_1.stop_reason == "tool_calls"

    expected_blocks = (
        {
            "type": "thinking",
            "thinking": "Let me think.",
            "signature": "sig_xyz",
            "extra_thinking": "keep",
        },
        {
            "type": "redacted_thinking",
            "data": "EqoBCgIYAhIM",
            "extra_redacted": 42,
        },
        {
            "type": "text",
            "text": "Looking up.",
            "citations": [{"id": "c1"}],
        },
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "list_tasks",
            "input": {"q": "ñ"},
            "caller": {"type": "direct"},
        },
        {
            "type": "tool_use",
            "id": "toolu_2",
            "name": "list_tasks",
            "input": {},
        },
    )
    # Exact equality proves no temporary assembly keys remain on any block.
    assert completed_1.continuation == expected_blocks
    assert all(type(block) is dict for block in completed_1.continuation)

    round_1 = ToolRound(
        items=completed_1.continuation,
        results=(
            ToolResult("toolu_1", '{"items":[]}'),
            ToolResult("toolu_2", '{"ok":true}'),
        ),
    )
    request_2 = replace(REQUEST, tools=(TOOL,), tool_rounds=(round_1,), allow_tool_calls=False)
    assert count(provider, request_2) == 40
    events_2 = collect(provider, request_2)
    assert events_2 == [
        TextDelta("All done."),
        Completed(
            stop_reason="end",
            usage=Usage(input_tokens=40, output_tokens=8),
            tool_calls=(),
            continuation=(),
        ),
    ]
    sent_2 = server.calls[1]
    assert sent_2["messages"][:-2] == ANTHROPIC_PAYLOAD["messages"]
    assert sent_2["messages"][-2:] == [
        {"role": "assistant", "content": list(expected_blocks)},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"items":[]}'},
                {"type": "tool_result", "tool_use_id": "toolu_2", "content": '{"ok":true}'},
            ],
        },
    ]
    assert sent_2["tool_choice"] == {"type": "none"}
    assert server.counts[0] == {
        k: v for k, v in sent_2.items() if k not in ("max_tokens", "stream")
    }


@pytest.mark.parametrize("stop", ["end_turn", "refusal"])
def test_continuation_is_empty_unless_stop_reason_is_tool_calls(stop: str) -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "thinking", "thinking": ""}),
            anthropic_block_delta(0, {"type": "thinking_delta", "thinking": "x"}),
            anthropic_block_delta(0, {"type": "signature_delta", "signature": "sig"}),
            anthropic_block_stop(0),
            anthropic_block_start(
                1, {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {}}
            ),
            anthropic_block_stop(1),
            anthropic_message_delta(stop),
            anthropic_message_stop(),
        ]
    )
    (completed,) = collect(anthropic_provider(server), replace(REQUEST, tools=(TOOL,)))
    assert isinstance(completed, Completed)
    assert completed.tool_calls == () and completed.continuation == ()


@pytest.mark.parametrize(
    "partial_json",
    ['{"q": "cut', "not json secret_leak", "[1, 2]", '"hello"', "42", "null", "true"],
)
def test_invalid_or_non_object_tool_json_raises_when_stop_reason_is_tool_use(
    partial_json: str,
) -> None:
    server = FakeAnthropic(
        [
            anthropic_message_start(),
            anthropic_block_start(
                0, {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {}}
            ),
            anthropic_block_delta(0, {"type": "input_json_delta", "partial_json": partial_json}),
            anthropic_block_stop(0),
            anthropic_message_delta("tool_use"),
            anthropic_message_stop(),
        ]
    )
    with pytest.raises(ProviderError) as raised:
        collect(anthropic_provider(server), replace(REQUEST, tools=(TOOL,)))
    assert raised.value.kind == "unknown" and raised.value.provider == "anthropic"
    assert "secret_leak" not in str(raised.value) and "secret_leak" not in raised.value.message
    assert server.closed is True


@pytest.mark.parametrize(
    ("event", "expected_kind"),
    [
        (
            {"type": "error", "error": {"type": "overloaded_error", "message": "secret text"}},
            "unavailable",
        ),
        (
            {"type": "error", "error": {"type": "api_error", "message": "secret text"}},
            "unavailable",
        ),
        (
            {"type": "error", "error": {"type": "rate_limit_error", "message": "secret text"}},
            "rate_limit",
        ),
        (
            {"type": "error", "error": {"type": "billing_error", "message": "secret text"}},
            "rate_limit",
        ),
        (
            {"type": "error", "error": {"type": "authentication_error", "message": "secret text"}},
            "auth",
        ),
        (
            {"type": "error", "error": {"type": "permission_error", "message": "secret text"}},
            "auth",
        ),
        (
            {"type": "error", "error": {"type": "invalid_request_error", "message": "secret text"}},
            "invalid_request",
        ),
        (
            {"type": "error", "error": {"type": "not_found_error", "message": "secret text"}},
            "invalid_request",
        ),
        (
            {"type": "error", "error": {"type": "request_too_large", "message": "secret text"}},
            "invalid_request",
        ),
        (
            {"type": "error", "error": {"type": "timeout_error", "message": "secret text"}},
            "timeout",
        ),
        ({"type": "error", "error": {"type": "future_error", "message": "secret text"}}, "unknown"),
        ({"type": "error"}, "unknown"),
        ({"type": "error", "error": "secret text"}, "unknown"),
        ({"type": "error", "error": None}, "unknown"),
        ({"type": "error", "error": {"message": "secret text"}}, "unknown"),
        ({"type": "error", "error": {"type": 123, "message": "secret text"}}, "unknown"),
    ],
)
def test_error_event_types_map_and_never_leak_provider_message(
    event: dict[str, Any], expected_kind: str
) -> None:
    server = FakeAnthropic([anthropic_message_start(), event])
    with pytest.raises(ProviderError) as raised:
        collect(anthropic_provider(server))
    assert raised.value.kind == expected_kind and raised.value.provider == "anthropic"
    assert "secret text" not in str(raised.value)
    assert "secret text" not in raised.value.message
    assert server.closed is True


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadError("cut"),
        {"type": "error", "error": {"type": "overloaded_error", "message": "secret text"}},
    ],
)
def test_no_retry_once_stream_has_started(
    failure: dict[str, Any] | Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    started: list[dict[str, Any] | Exception] = [
        anthropic_message_start(),
        anthropic_block_start(0, {"type": "text", "text": ""}),
        anthropic_block_delta(0, {"type": "text_delta", "text": "Hi"}),
        failure,
    ]
    server = FakeAnthropic(scripts=[started, anthropic_stream("retry succeeded")])
    with pytest.raises(ProviderError) as raised:
        collect(anthropic_provider(server, max_retries=2))
    assert raised.value.kind == "unavailable"
    assert len(server.calls) == 1
    assert server.closed is True


@pytest.mark.parametrize(
    "events",
    [
        # Stream ends without message_stop.
        [],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            anthropic_block_delta(0, {"type": "text_delta", "text": "Hi"}),
            anthropic_message_delta("end_turn"),
        ],
        # Missing or non-dict message in message_start.
        [{"type": "message_start"}, anthropic_message_stop()],
        [{"type": "message_start", "message": None}, anthropic_message_stop()],
        [{"type": "message_start", "message": "bad"}, anthropic_message_stop()],
        # Wrong index or content_block in content_block_start.
        [
            anthropic_message_start(),
            {"type": "content_block_start", "content_block": {"type": "text", "text": ""}},
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            {
                "type": "content_block_start",
                "index": "0",
                "content_block": {"type": "text", "text": ""},
            },
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            {
                "type": "content_block_start",
                "index": True,
                "content_block": {"type": "text", "text": ""},
            },
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            {
                "type": "content_block_start",
                "index": -1,
                "content_block": {"type": "text", "text": ""},
            },
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            {"type": "content_block_start", "index": 0},
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            {"type": "content_block_start", "index": 0, "content_block": "bad"},
            anthropic_message_stop(),
        ],
        # Wrong index or delta in content_block_delta.
        [
            anthropic_message_start(),
            anthropic_block_delta(99, {"type": "text_delta", "text": "Hi"}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            {
                "type": "content_block_delta",
                "index": "0",
                "delta": {"type": "text_delta", "text": "Hi"},
            },
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            {"type": "content_block_delta", "index": 0, "delta": "bad"},
            anthropic_message_stop(),
        ],
        # Non-string text, thinking, signature or partial_json.
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            anthropic_block_delta(0, {"type": "text_delta", "text": 123}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            anthropic_block_delta(0, {"type": "text_delta", "text": None}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "thinking", "thinking": ""}),
            anthropic_block_delta(0, {"type": "thinking_delta", "thinking": 123}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "thinking", "thinking": ""}),
            anthropic_block_delta(0, {"type": "signature_delta", "signature": 123}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(
                0, {"type": "tool_use", "id": "toolu_1", "name": "list_tasks", "input": {}}
            ),
            anthropic_block_delta(0, {"type": "input_json_delta", "partial_json": 123}),
            anthropic_message_delta("tool_use"),
            anthropic_message_stop(),
        ],
        # Usage of the wrong type in message_start or message_delta.
        [anthropic_message_start(usage="bad"), anthropic_message_stop()],
        [
            anthropic_message_start(usage={"input_tokens": "10", "output_tokens": 1}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(usage={"input_tokens": True, "output_tokens": 1}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(
                usage={"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": "3"}
            ),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_message_delta("end_turn", usage="bad"),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_message_delta("end_turn", usage={"output_tokens": "5"}),
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_message_delta("end_turn", usage={"output_tokens": False}),
            anthropic_message_stop(),
        ],
        # Malformed message_delta.delta or incomplete tool_use block.
        [
            anthropic_message_start(),
            {"type": "message_delta", "delta": "bad", "usage": {"output_tokens": 1}},
            anthropic_message_stop(),
        ],
        [
            anthropic_message_start(),
            anthropic_block_start(0, {"type": "tool_use"}),
            anthropic_message_delta("tool_use"),
            anthropic_message_stop(),
        ],
    ],
)
def test_truncated_and_malformed_streams_raise_unknown_and_close(
    events: list[dict[str, Any]],
) -> None:
    server = FakeAnthropic(events)
    with pytest.raises(ProviderError) as raised:
        collect(anthropic_provider(server))
    assert raised.value.kind == "unknown" and raised.value.provider == "anthropic"
    assert server.closed is True


def test_connection_closes_when_consumer_stops_early() -> None:
    server = FakeAnthropic(anthropic_stream("Hel", "lo"))
    provider = anthropic_provider(server)

    async def stop_after_first() -> None:
        stream = provider.stream(REQUEST)
        assert isinstance(stream, AsyncGenerator)
        async with aclosing(stream):
            assert await anext(stream) == TextDelta("Hel")

    asyncio.run(stop_after_first())
    assert server.closed is True


def test_cache_true_sets_top_level_and_system_cache_control() -> None:
    round_ = ToolRound(
        items=(THINKING_BLOCK, TOOL_USE_BLOCK),
        results=(ToolResult("toolu_1", '{"items":[]}'),),
    )
    server = FakeAnthropic(anthropic_stream("Hi"), counted={"input_tokens": 42})
    provider = anthropic_provider(server)
    request = replace(REQUEST, cache=True, tools=(TOOL,), tool_rounds=(round_,))

    collect(provider, request)
    assert count(provider, request) == 42
    (sent,), (counted,) = server.calls, server.counts

    expected_system = [
        {"type": "text", "text": REQUEST.system, "cache_control": {"type": "ephemeral"}}
    ]
    assert sent["cache_control"] == {"type": "ephemeral"}
    assert sent["system"] == expected_system
    assert not has_key(sent, "ttl")
    assert not has_key(sent["tools"], "cache_control")
    assert not has_key(sent["messages"], "cache_control")

    assert "cache_control" not in counted
    assert counted["system"] == expected_system
    assert not has_key(counted, "ttl")
    assert counted == {
        k: v for k, v in sent.items() if k not in ("max_tokens", "stream", "cache_control")
    }


def test_what_goes_with_a_message_stays_out_of_the_cached_part() -> None:
    asked = replace(REQUEST.messages[-1], aside="Related")
    request = replace(REQUEST, messages=(*REQUEST.messages[:-1], asked))
    for cache in (True, False):
        server = FakeAnthropic(anthropic_stream("Hi"))
        collect(anthropic_provider(server), replace(request, cache=cache))
        text: dict[str, Any] = {"type": "text", "text": asked.content}
        if cache:
            text["cache_control"] = {"type": "ephemeral"}
        assert server.calls[0]["messages"][-1] == {
            "role": "user",
            "content": [text, {"type": "text", "text": "Related"}],
        }


def test_cache_false_keeps_plain_system_and_no_cache_control() -> None:
    server = FakeAnthropic(anthropic_stream("Hi"), counted={"input_tokens": 12})
    provider = anthropic_provider(server)
    request = replace(REQUEST, cache=False, tools=(TOOL,))

    collect(provider, request)
    assert count(provider, request) == 12
    (sent,), (counted,) = server.calls, server.counts

    assert sent["system"] == REQUEST.system
    for body in (sent, counted):
        assert not has_key(body, "cache_control") and not has_key(body, "ttl")
    assert counted == {k: v for k, v in sent.items() if k not in ("max_tokens", "stream")}


@pytest.mark.parametrize("use_cache", [False, True])
def test_usage_parses_cache_counts_regardless_of_cache_flag(use_cache: bool) -> None:
    server = FakeAnthropic(
        anthropic_stream("Hi", input_tokens=7, output_tokens=9, cache_write=12, cache_read=30)
    )
    events = collect(anthropic_provider(server), replace(REQUEST, cache=use_cache))
    assert events[-1] == Completed(
        stop_reason="end",
        usage=Usage(49, 9, cache_read_tokens=30, cache_write_tokens=12),
    )


@pytest.mark.parametrize("where", ["start", "delta"])
@pytest.mark.parametrize("field", ["cache_creation_input_tokens", "cache_read_input_tokens"])
@pytest.mark.parametrize("bad", ["3", True, False, 1.5, -1])
def test_malformed_cache_counts_raise_unknown_without_completed(
    where: str, field: str, bad: Any
) -> None:
    if where == "start":
        events = [
            anthropic_message_start(usage={"input_tokens": 10, "output_tokens": 1, field: bad}),
            anthropic_message_delta("end_turn", output_tokens=5),
            anthropic_message_stop(),
        ]
    else:
        events = [
            anthropic_message_start(input_tokens=10, output_tokens=1),
            anthropic_block_start(0, {"type": "text", "text": ""}),
            anthropic_block_delta(0, {"type": "text_delta", "text": "Hi"}),
            anthropic_block_stop(0),
            anthropic_message_delta("end_turn", usage={"output_tokens": 5, field: bad}),
            anthropic_message_stop(),
        ]
    server = FakeAnthropic(events)
    seen: list[StreamEvent] = []

    async def run() -> None:
        async for event in anthropic_provider(server).stream(REQUEST):
            seen.append(event)

    with pytest.raises(ProviderError) as raised:
        asyncio.run(run())
    assert raised.value.kind == "unknown" and raised.value.provider == "anthropic"
    assert not any(isinstance(event, Completed) for event in seen)
    assert server.closed is True
