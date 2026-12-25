import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

import httpx

from app.ai.providers.base import (
    ChatMessage,
    Completed,
    ErrorKind,
    GenerationRequest,
    ProviderError,
    StopReason,
    StreamEvent,
    TextDelta,
    ToolCall,
    Usage,
    checked_token_count,
)
from app.ai.providers.transport import ProviderTransport

BASE_URL = "https://api.anthropic.com/v1"

_STOP_REASONS: dict[str, StopReason] = {
    "max_tokens": "max_tokens",
    "refusal": "refusal",
    "tool_use": "tool_calls",
}
# An `error` event arrives after a 200, so its type stands in for the HTTP status.
_ERROR_KINDS: dict[str, ErrorKind] = {
    "authentication_error": "auth",
    "permission_error": "auth",
    "rate_limit_error": "rate_limit",
    "billing_error": "rate_limit",
    "timeout_error": "timeout",
    "overloaded_error": "unavailable",
    "api_error": "unavailable",
    "invalid_request_error": "invalid_request",
    "not_found_error": "invalid_request",
    "request_too_large": "invalid_request",
}
_INPUT_COUNTS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_CACHE = {"type": "ephemeral"}  # lasts 5 minutes from its last use


def _content(message: ChatMessage, cache: bool) -> Any:
    if not message.aside:
        return message.content
    text: dict[str, Any] = {"type": "text", "text": message.content}
    if cache:
        text["cache_control"] = _CACHE
    return [text, {"type": "text", "text": message.aside}]


def _input_params(request: GenerationRequest) -> dict[str, Any]:
    """What the model reads, shared by generation and counting so the two cannot diverge."""
    messages: list[dict[str, Any]] = [
        {"role": m.role, "content": _content(m, request.cache)} for m in request.messages
    ]
    for round_ in request.tool_rounds:
        # The whole assistant turn, thinking blocks included and unchanged: the API rejects
        # edited ones. Every result of a round goes in one user message.
        messages.append({"role": "assistant", "content": list(round_.items)})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": r.call_id, "content": r.output}
                    for r in round_.results
                ],
            }
        )
    # The mark ends a prefix (tools, then system) that other conversations can reuse, and that
    # the last call of a turn still reads although its `tool_choice` changes.
    system: Any = request.system
    if request.cache:
        system = [{"type": "text", "text": system, "cache_control": _CACHE}]
    params: dict[str, Any] = {
        "model": request.model,
        "system": system,
        "messages": messages,
    }
    if request.tools:
        params["tools"] = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters}
            for t in request.tools
        ]
        params["tool_choice"] = {"type": "auto" if request.allow_tool_calls else "none"}
    # Thinking is left at the model's default (adaptive). Effort is the supported way
    # to control how much the model thinks, and thinking is billed as output tokens.
    # The request is the only source: None sends no effort, and the value is never a
    # top-level `reasoning`. The catalog validates it against the model's own list.
    if request.reasoning_effort is not None:
        params["output_config"] = {"effort": request.reasoning_effort}
    return params


class AnthropicProvider:
    """Claude over HTTP (Messages API, streaming)."""

    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        *,
        max_retries: int = 1,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # One retry by default: enough for a blip, and it bounds the worst-case wait.
        self._http = ProviderTransport(
            self.name,
            BASE_URL,
            {"Authorization": f"Bearer {api_key}", "anthropic-version": "2026-10-21"},
            max_retries=max_retries,
            transport=transport,
        )

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        """The Messages token count for exactly the input `stream` would send."""
        result = await self._http.post(
            "/messages/count_tokens", _input_params(request), request.timeout_seconds
        )
        return checked_token_count(self.name, result.get("input_tokens"))

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        # Current Claude models reject sampling parameters, so temperature is never sent.
        params: dict[str, Any] = {
            **_input_params(request),
            "max_tokens": request.max_output_tokens,
            "stream": True,
        }
        if request.cache:
            params["cache_control"] = _CACHE  # and the conversation so far
        message = _Message()
        completed: Completed | None = None
        async with aclosing(
            self._http.events("/messages", params, request.timeout_seconds)
        ) as events:
            async for event in events:
                if event.get("type") == "error":
                    raise self._stream_error(event)
                try:
                    text = message.add(event)
                    if event.get("type") == "message_stop":
                        completed = message.completed()
                except (AttributeError, LookupError, TypeError, ValueError):
                    raise ProviderError("unknown", self.name, "malformed event") from None
                if text is not None:
                    yield TextDelta(text)

        if completed is None:
            raise ProviderError("unknown", self.name, "stream ended without a final event")
        yield completed

    def _stream_error(self, event: dict[str, Any]) -> ProviderError:
        error = event.get("error")
        name = error.get("type") if isinstance(error, dict) else None
        if not isinstance(name, str) or name not in _ERROR_KINDS:
            return ProviderError("unknown", self.name, "error event")
        return ProviderError(_ERROR_KINDS[name], self.name, name)


class _Message:
    """The reply put together from its events. A malformed event raises a built-in error."""

    def __init__(self) -> None:
        self._blocks: list[dict[str, Any]] = []
        self._tool_json: dict[int, str] = {}
        self._counts: dict[str, int] = {}
        self._stop_reason: str | None = None

    def add(self, event: dict[str, Any]) -> str | None:
        """Take one event in; returns the text to show, if it brings any."""
        kind = event.get("type")
        if kind == "message_start":
            self._count(event["message"].get("usage"))
        elif kind == "content_block_start":
            if event["index"] != len(self._blocks):
                raise ValueError("block out of order")
            self._blocks.append({**event["content_block"]})
        elif kind == "content_block_delta":
            return self._add_delta(event["index"], event["delta"])
        elif kind == "message_delta":
            self._stop_reason = event["delta"].get("stop_reason")
            self._count(event.get("usage"))
        return None

    def _add_delta(self, index: int, delta: dict[str, Any]) -> str | None:
        block = self._blocks[index]
        kind = delta.get("type")
        if kind == "text_delta":
            text: str = delta["text"]
            block["text"] += text
            return text
        if kind == "thinking_delta":
            block["thinking"] += delta["thinking"]
        elif kind == "signature_delta":
            block["signature"] = "" + delta["signature"]  # it comes whole; must be text
        elif kind == "input_json_delta":
            self._tool_json[index] = self._tool_json.get(index, "") + delta["partial_json"]
        return None

    def _count(self, usage: dict[str, Any] | None) -> None:
        """Counts are running totals: a later one replaces the earlier one."""
        for name, value in (usage or {}).items():
            if value is None or name not in (*_INPUT_COUNTS, "output_tokens"):
                continue
            if type(value) is not int or value < 0:
                raise ValueError("token count is not a non-negative integer")
            self._counts[name] = value

    def completed(self) -> Completed:
        usage = None
        if "input_tokens" in self._counts and "output_tokens" in self._counts:
            # The API's `input_tokens` leaves cached tokens out; ours is the total.
            usage = Usage(
                input_tokens=sum(self._counts.get(name, 0) for name in _INPUT_COUNTS),
                output_tokens=self._counts["output_tokens"],
                cache_read_tokens=self._counts.get("cache_read_input_tokens", 0),
                cache_write_tokens=self._counts.get("cache_creation_input_tokens", 0),
            )
        stop = _STOP_REASONS.get(self._stop_reason or "", "end")
        if stop != "tool_calls":
            # A call cut off by the output limit may have incomplete arguments: only a turn
            # that ended by asking for tools runs them.
            return Completed(stop_reason=stop, usage=usage)
        for index, text in self._tool_json.items():
            if text:
                arguments = json.loads(text)
                if not isinstance(arguments, dict):
                    raise TypeError("tool input is not an object")
                self._blocks[index]["input"] = arguments
        return Completed(
            stop_reason=stop,
            usage=usage,
            tool_calls=tuple(
                ToolCall(call_id=b["id"], name=b["name"], arguments=json.dumps(b["input"]))
                for b in self._blocks
                if b["type"] == "tool_use"
            ),
            continuation=tuple(self._blocks),
        )
