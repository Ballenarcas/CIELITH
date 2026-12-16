import json
from collections.abc import AsyncIterator
from typing import Any

import anthropic

from app.ai.providers.base import (
    Completed,
    GenerationRequest,
    ProviderError,
    StopReason,
    StreamEvent,
    TextDelta,
    ToolCall,
    Usage,
    checked_token_count,
    normalize_sdk_error,
)

_STOP_REASONS: dict[str, StopReason] = {
    "max_tokens": "max_tokens",
    "refusal": "refusal",
    "tool_use": "tool_calls",
}


def _input_params(request: GenerationRequest) -> dict[str, Any]:
    """What the model reads, shared by generation and counting so the two cannot diverge."""
    messages: list[dict[str, Any]] = [
        {"role": m.role, "content": m.content} for m in request.messages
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
    params: dict[str, Any] = {
        "model": request.model,
        "system": request.system,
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
    """Claude through the official Anthropic SDK (Messages API, streaming)."""

    name = "anthropic"

    def __init__(self, api_key: str, *, client: Any = None, max_retries: int = 1) -> None:
        # One SDK retry by default: enough for a blip, and it bounds the worst-case wait.
        self._client: Any = client or anthropic.AsyncAnthropic(
            api_key=api_key, max_retries=max_retries
        )

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        """`messages.count_tokens` for exactly the input `stream` would send."""
        counter = getattr(getattr(self._client, "messages", None), "count_tokens", None)
        if counter is None:
            raise ProviderError("unknown", self.name, "no input token counter in the SDK client")
        try:
            result = await counter(**_input_params(request), timeout=request.timeout_seconds)
        except anthropic.APIError as exc:
            raise normalize_sdk_error(anthropic, self.name, exc) from exc
        return checked_token_count(self.name, getattr(result, "input_tokens", None))

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        params: dict[str, Any] = {
            **_input_params(request),
            "max_tokens": request.max_output_tokens,
            "timeout": request.timeout_seconds,
        }
        # Current Claude models reject sampling parameters, so temperature is never sent.
        try:
            async with self._client.messages.stream(**params) as stream:
                async for text in stream.text_stream:
                    yield TextDelta(text)
                final = await stream.get_final_message()
        except ProviderError:
            raise
        except anthropic.APIError as exc:
            raise normalize_sdk_error(anthropic, self.name, exc) from exc

        usage = final.usage
        # Cached tokens are reported separately; this app does not use caching yet, so
        # they are zero, but they are counted as input rather than silently dropped.
        input_tokens = (
            usage.input_tokens
            + (getattr(usage, "cache_creation_input_tokens", None) or 0)
            + (getattr(usage, "cache_read_input_tokens", None) or 0)
        )
        stop = _STOP_REASONS.get(final.stop_reason or "", "end")
        # A call cut off by the output limit may have incomplete arguments: only a turn that
        # ended by asking for tools runs them.
        content = tuple(final.content) if stop == "tool_calls" else ()
        yield Completed(
            stop_reason=stop,
            usage=Usage(input_tokens=input_tokens, output_tokens=usage.output_tokens),
            tool_calls=tuple(
                ToolCall(call_id=b.id, name=b.name, arguments=json.dumps(b.input))
                for b in content
                if b.type == "tool_use"
            ),
            continuation=content,
        )
