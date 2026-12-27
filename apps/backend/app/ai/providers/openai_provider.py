import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

import httpx

from app.ai.providers.base import (
    ChatMessage,
    Completed,
    GenerationRequest,
    ProviderError,
    StopReason,
    StreamEvent,
    TextDelta,
    ToolCall,
    Transcript,
    Usage,
    checked_token_count,
)
from app.ai.providers.transport import ProviderTransport

BASE_URL = "https://api.openai.com/v1"


class OpenAIProvider:
    """OpenAI over HTTP (Responses API, streaming)."""

    name = "openai"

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
            {"Authorization": f"Bearer {api_key}"},
            max_retries=max_retries,
            transport=transport,
        )

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        """Responses input-token count for exactly the input `stream` would send."""
        result = await self._http.post(
            "/responses/input_tokens", _input_params(request), request.timeout_seconds
        )
        return checked_token_count(self.name, result.get("input_tokens"))

    async def transcribe(self, wav: bytes, *, model: str, timeout_seconds: float) -> Transcript:
        """OpenAI does not keep the audio of this endpoint or train on it."""
        result = await self._http.upload(
            "/audio/transcriptions", {"model": model}, ("speech.wav", wav), timeout_seconds
        )
        text = result.get("text")
        if not isinstance(text, str):
            raise ProviderError("unknown", self.name, "the answer has no text")
        # [{"code": "es"}], and an empty list if it is not sure.
        match result.get("languages"):
            case [{"code": str(code)}, *_] if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z]{2,4})?", code):
                return Transcript(text.strip(), code)
        return Transcript(text.strip())

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        params: dict[str, Any] = {
            **_input_params(request),
            "max_output_tokens": request.max_output_tokens,
            "stream": True,
            # CIELITH keeps the conversation itself; do not also retain it at the provider.
            "store": False,
            # Always sent: by default OpenAI caches, and charges for it. "explicit" without
            # any breakpoint turns it off.
            "prompt_cache_options": {"mode": "implicit" if request.cache else "explicit"},
        }
        if request.tools and request.reasoning_effort is not None:
            # With nothing stored at OpenAI, a reasoning model needs its own reasoning back
            # alongside its tool calls; the encrypted form is what makes that possible.
            params["include"] = ["reasoning.encrypted_content"]
        if request.temperature is not None:
            params["temperature"] = request.temperature

        completed: Completed | None = None
        refused = False
        async with aclosing(
            self._http.events("/responses", params, request.timeout_seconds)
        ) as events:
            async for event in events:
                kind = event.get("type")
                if kind in ("response.output_text.delta", "response.refusal.delta"):
                    refused = refused or kind == "response.refusal.delta"
                    text = event.get("delta")
                    if not isinstance(text, str):
                        raise ProviderError("unknown", self.name, "malformed text event")
                    yield TextDelta(text)
                elif kind in ("response.completed", "response.incomplete"):
                    try:
                        completed = _completed(event["response"], kind, refused)
                    except (KeyError, TypeError, AttributeError, ValueError):
                        completed = None
                    if completed is None:
                        raise ProviderError("unknown", self.name, "malformed final event")
                elif kind == "response.failed":
                    raise ProviderError("unknown", self.name, "response.failed")
                elif kind == "error" or event.get("error"):
                    raise ProviderError("unknown", self.name, _error_code(event.get("code")))

        if completed is None:
            raise ProviderError("unknown", self.name, "stream ended without a final event")
        yield completed


def _error_code(code: object) -> str:
    """The provider's error code if it looks like one: free text never reaches the log."""
    return code if isinstance(code, str) and re.fullmatch(r"\w{1,64}", code) else "error"


def _content(message: ChatMessage, cache: bool) -> Any:
    if not message.aside:
        return message.content
    text: dict[str, Any] = {"type": "input_text", "text": message.content}
    if cache:
        text["prompt_cache_breakpoint"] = {"mode": "explicit"}
    return [text, {"type": "input_text", "text": message.aside}]


def _input_params(request: GenerationRequest) -> dict[str, Any]:
    """What the model reads, shared by generation and counting so the two cannot diverge."""
    items: list[Any] = [
        {"role": m.role, "content": _content(m, request.cache)} for m in request.messages
    ]
    for round_ in request.tool_rounds:
        items.extend(round_.items)
        items.extend(
            {"type": "function_call_output", "call_id": r.call_id, "output": r.output}
            for r in round_.results
        )
    params: dict[str, Any] = {"model": request.model, "input": items}
    if request.cache:
        # From GPT-6.2 on, `instructions` go after the input and are never cached. The
        # breakpoint lets other conversations reuse the tools and this message.
        block = {
            "type": "input_text",
            "text": request.system,
            "prompt_cache_breakpoint": {"mode": "explicit"},
        }
        items.insert(0, {"role": "developer", "content": [block]})
    else:
        params["instructions"] = request.system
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


def _completed(response: dict[str, Any], kind: str, refused: bool) -> Completed:
    stop: StopReason = "end"
    if refused:
        stop = "refusal"
    elif kind == "response.incomplete":
        # The only incomplete reason a plain chat request can hit is the output limit;
        # any other reason is still reported as cut short rather than as complete.
        stop = "max_tokens"
    output = tuple(response.get("output") or ())
    calls = tuple(
        ToolCall(call_id=item["call_id"], name=item["name"], arguments=item["arguments"])
        for item in output
        if item.get("type") == "function_call"
    )
    if calls and stop == "end":
        stop = "tool_calls"
    usage = response.get("usage")
    return Completed(
        stop_reason=stop,
        usage=_usage(usage) if usage is not None else None,
        tool_calls=calls if stop == "tool_calls" else (),
        continuation=output if stop == "tool_calls" else (),
    )


def _usage(usage: dict[str, Any]) -> Usage:
    """Raises a built-in error if the counts are malformed."""
    details = usage.get("input_tokens_details") or {}
    read, write = details.get("cached_tokens"), details.get("cache_write_tokens")
    read = 0 if read is None else read
    write = 0 if write is None else write
    counts = (usage["input_tokens"], usage["output_tokens"], read, write)
    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError("a token count is not a non-negative integer")
    if read + write > usage["input_tokens"]:
        raise ValueError("more cached tokens than input tokens")
    return Usage(*counts)
