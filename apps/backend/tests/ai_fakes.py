"""Test doubles for the AI layer. Nothing here talks to a real provider."""

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from app.ai.pricing import Catalog, load_catalog
from app.ai.providers.base import (
    ChatProvider,
    Completed,
    GenerationRequest,
    ProviderError,
    StreamEvent,
    TextDelta,
    ToolCall,
    Transcriber,
    Usage,
)


class FakeProvider:
    """Replays scripted events; an exception in the script is raised at that point."""

    # "openai" is the default provider.
    def __init__(
        self,
        name: str = "openai",
        script: Sequence[Any] | None = None,
        input_tokens: int | Exception = 100,
        calls: Sequence[Sequence[Any]] | None = None,
    ) -> None:
        self.name = name
        self.script: list[Any] = list(script) if script is not None else reply("Hello there")
        # One script per provider call of a turn (tools make a turn several calls); the
        # last one repeats if the turn makes more calls than there are scripts.
        self.calls: list[list[Any]] | None = [list(c) for c in calls] if calls else None
        self.requests: list[GenerationRequest] = []
        self.input_tokens = input_tokens
        self.count_requests: list[GenerationRequest] = []

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        self.count_requests.append(request)
        if isinstance(self.input_tokens, Exception):
            raise self.input_tokens
        return self.input_tokens

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        script = self.script
        if self.calls is not None:
            script = self.calls[min(len(self.requests), len(self.calls)) - 1]
        for item in script:
            if isinstance(item, Exception):
                raise item
            yield item


DEFAULT_USAGE = Usage(1000, 500)


def reply(
    *chunks: str, usage: Usage | None = DEFAULT_USAGE, stop: str = "end"
) -> list[StreamEvent]:
    events: list[StreamEvent] = [TextDelta(chunk) for chunk in chunks]
    events.append(Completed(stop_reason=stop, usage=usage))  # type: ignore[arg-type]
    return events


def ask_tools(
    *calls: tuple[str, str],
    text: str = "",
    usage: Usage | None = DEFAULT_USAGE,
    items: tuple[Any, ...] = ("provider-item",),
) -> list[StreamEvent]:
    """One provider call that ends by asking for tools: `calls` are (name, JSON arguments)."""
    events: list[StreamEvent] = [TextDelta(text)] if text else []
    events.append(
        Completed(
            stop_reason="tool_calls",
            usage=usage,
            tool_calls=tuple(ToolCall(f"call_{i}", n, a) for i, (n, a) in enumerate(calls)),
            continuation=items,
        )
    )
    return events


def catalog_with_unverified_anthropic() -> Catalog:
    """The shipped catalog as it would be with Anthropic models nobody has checked."""
    document = json.loads(load_catalog().model_dump_json(exclude={"fx"}))
    for model in document["providers"]["anthropic"]["models"]:
        for key in ("context_window_tokens", "max_output_tokens", "reasoning_efforts"):
            model[key] = None
        model["default_reasoning_effort"] = None
        model["verification"] = {
            "metadata": "unverified",
            "live_access": "unverified",
            "last_checked_on": None,
            "source": None,
        }
    return Catalog.model_validate(document)


def catalog_without_cache_prices() -> Catalog:
    """The shipped catalog with cache prices removed from every model."""
    document = json.loads(load_catalog().model_dump_json(exclude={"fx"}))
    for entry in document["providers"].values():
        for model in entry["models"]:
            model.pop("cache_read_per_mtok", None)
            model.pop("cache_write_per_mtok", None)
    return Catalog.model_validate(document)


class FakeRegistry:
    def __init__(self, *providers: ChatProvider, known: Sequence[str] = ("anthropic", "openai")):
        self._providers = {p.name: p for p in providers}
        self._known = list(known)
        # Every get() call, so tests can prove a refusal happened before any provider lookup.
        self.gets: list[str] = []

    def names(self) -> list[str]:
        return self._known

    def is_configured(self, name: str) -> bool:
        return name in self._providers

    def get(self, name: str) -> ChatProvider:
        self.gets.append(name)
        if name not in self._providers:
            raise ProviderError("not_configured", name)
        return self._providers[name]

    def transcriber(self, name: str) -> Transcriber:
        provider = self.get(name)
        assert isinstance(provider, Transcriber)
        return provider
