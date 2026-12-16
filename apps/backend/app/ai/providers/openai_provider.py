from collections.abc import AsyncIterator
from typing import Any

import openai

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


class OpenAIProvider:
    """OpenAI through the official SDK (Responses API, streaming)."""

    name = "openai"

    def __init__(self, api_key: str, *, client: Any = None, max_retries: int = 1) -> None:
        self._client: Any = client or openai.AsyncOpenAI(api_key=api_key, max_retries=max_retries)

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        """Responses input-token count for exactly the input `stream` would send."""
        counter = getattr(getattr(self._client, "responses", None), "input_tokens", None)
        if counter is None:
            raise ProviderError("unknown", self.name, "no input token counter in the SDK client")
        try:
            result = await counter.count(**_input_params(request), timeout=request.timeout_seconds)
        except openai.APIError as exc:
            raise normalize_sdk_error(openai, self.name, exc) from exc
        return checked_token_count(self.name, getattr(result, "input_tokens", None))

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        params: dict[str, Any] = {
            **_input_params(request),
            "max_output_tokens": request.max_output_tokens,
            "stream": True,
            # CIELITH keeps the conversation itself; do not also retain it at the provider.
            "store": False,
            "timeout": request.timeout_seconds,
        }
        if request.tools and request.reasoning_effort is not None:
            # With nothing stored at OpenAI, a reasoning model needs its own reasoning back
            # alongside its tool calls; the encrypted form is what makes that possible.
            params["include"] = ["reasoning.encrypted_content"]
        if request.temperature is not None:
            params["temperature"] = request.temperature

        completed: Completed | None = None
        refused = False
        try:
            stream = await self._client.responses.create(**params)
            try:
                async for event in stream:
                    kind = event.type
                    if kind == "response.output_text.delta":
                        yield TextDelta(event.delta)
                    elif kind == "response.refusal.delta":
                        refused = True
                        yield TextDelta(event.delta)
                    elif kind in ("response.completed", "response.incomplete"):
                        completed = _completed(event.response, kind, refused)
                    elif kind == "response.failed":
                        raise ProviderError("unknown", self.name, "response.failed")
                    elif kind == "error":
                        raise ProviderError("unknown", self.name, str(event.code or "error"))
            finally:
                close = getattr(stream, "close", None)
                if close is not None:
                    await close()
        except ProviderError:
            raise
        except openai.APIError as exc:
            raise normalize_sdk_error(openai, self.name, exc) from exc

        if completed is None:
            raise ProviderError("unknown", self.name, "stream ended without a final event")
        yield completed


def _input_params(request: GenerationRequest) -> dict[str, Any]:
    """What the model reads, shared by generation and counting so the two cannot diverge."""
    items: list[Any] = [{"role": m.role, "content": m.content} for m in request.messages]
    for round_ in request.tool_rounds:
        items.extend(round_.items)
        items.extend(
            {"type": "function_call_output", "call_id": r.call_id, "output": r.output}
            for r in round_.results
        )
    params: dict[str, Any] = {
        "model": request.model,
        "instructions": request.system,
        "input": items,
    }
    if request.reasoning_effort is not None:
        params["reasoning"] = {"effort": request.reasoning_effort}
    if request.tools:
        # Not `strict`: the arguments are validated by CIELITH either way, and strict mode
        # forbids optional parameters.
        params["tools"] = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "strict": False,
            }
            for tool in request.tools
        ]
        params["tool_choice"] = "auto" if request.allow_tool_calls else "none"
    return params


def _completed(response: Any, kind: str, refused: bool) -> Completed:
    stop: StopReason = "end"
    if refused:
        stop = "refusal"
    elif kind == "response.incomplete":
        # The only incomplete reason a plain chat request can hit is the output limit;
        # any other reason is still reported as cut short rather than as complete.
        stop = "max_tokens"
    output = getattr(response, "output", None)
    output = tuple(output) if isinstance(output, list | tuple) else ()
    calls = tuple(
        ToolCall(call_id=item.call_id, name=item.name, arguments=item.arguments)
        for item in output
        if getattr(item, "type", None) == "function_call"
    )
    if calls and stop == "end":
        stop = "tool_calls"
    usage = response.usage
    return Completed(
        stop_reason=stop,
        usage=Usage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)
        if usage is not None
        else None,
        tool_calls=calls if stop == "tool_calls" else (),
        continuation=output if stop == "tool_calls" else (),
    )
