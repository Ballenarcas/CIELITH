"""The contract every LLM provider adapter implements.

Nothing outside `app/ai/providers` imports a provider SDK: the rest of the application
only sees these plain types, so providers can be added or swapped without touching
conversations, persistence or the frontend.
"""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant"]
StopReason = Literal["end", "max_tokens", "refusal", "tool_calls"]
ErrorKind = Literal[
    "not_configured", "auth", "rate_limit", "timeout", "unavailable", "invalid_request", "unknown"
]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class ToolSpec:
    """A read-only function the model may ask CIELITH to run."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str  # the JSON text exactly as the model wrote it: never trusted


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    output: str


@dataclass(frozen=True)
class ToolRound:
    """One model call that asked for tools, and the answers to send back with it."""

    # Provider-specific items from that call (the calls and, for reasoning models, their
    # reasoning), re-sent unchanged because nothing is stored at the provider.
    items: tuple[Any, ...]
    results: tuple[ToolResult, ...]


@dataclass(frozen=True)
class GenerationRequest:
    model: str
    system: str
    messages: Sequence[ChatMessage]
    max_output_tokens: int
    timeout_seconds: float
    # Only sent to models whose catalog entry says they accept it.
    temperature: float | None = None
    # From the selected model's catalog entry; None means the adapter sends no effort.
    reasoning_effort: str | None = None
    # Read-only tools offered to the model; empty means none. An adapter that cannot
    # offer them raises `ProviderError("invalid_request")`, it never drops them silently.
    tools: Sequence[ToolSpec] = ()
    # Earlier calls of the same turn that asked for tools, oldest first.
    tool_rounds: Sequence[ToolRound] = ()
    # False on the last call of a turn: the model must answer in text.
    allow_tool_calls: bool = True


@dataclass(frozen=True)
class Usage:
    """Token counts as reported by the provider (never estimated here)."""

    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class Completed:
    """Last event of a successful stream."""

    stop_reason: StopReason
    # None when the provider did not report usage; the caller then estimates and says so.
    usage: Usage | None
    # Only with stop_reason "tool_calls": what the model asked for, and the provider items
    # to send back in the next `ToolRound`.
    tool_calls: tuple[ToolCall, ...] = ()
    continuation: tuple[Any, ...] = ()


StreamEvent = TextDelta | Completed

# Safe to show to the user: no provider payloads, keys or prompts.
_MESSAGES: dict[ErrorKind, str] = {
    "not_configured": "This provider has no API key configured on the server.",
    "auth": "The provider rejected the API key. Check the key configured on the server.",
    "rate_limit": "The provider is rate limiting requests or the account is out of credit.",
    "timeout": "The provider took too long to respond.",
    "unavailable": "The provider is temporarily unavailable.",
    "invalid_request": "The provider rejected the request. The selected model may be wrong.",
    "unknown": "The provider returned an unexpected error.",
}


class ProviderError(Exception):
    """A provider failure, normalized so callers never handle SDK exception classes."""

    def __init__(self, kind: ErrorKind, provider: str, detail: str | None = None) -> None:
        self.kind = kind
        self.provider = provider
        self.message = _MESSAGES[kind]
        # For server logs only; may contain provider text, never shown to the user.
        self.detail = detail
        super().__init__(f"{provider}: {kind}" + (f" ({detail})" if detail else ""))

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate_limit", "timeout", "unavailable")


class ChatProvider(Protocol):
    name: str

    def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        """Yield text deltas, then exactly one `Completed`. Raises `ProviderError`."""
        ...

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        """The provider's own count of the input tokens `stream(request)` would send.

        Uses the same model, instructions, messages and effort as the generation, and makes
        no generation call. Raises `ProviderError` when the provider cannot count or returns
        no usable count; never returns a guess or zero in place of a failed count.
        """
        ...


def checked_token_count(provider: str, value: object) -> int:
    """The provider's input-token count, or `ProviderError` if it is missing or not positive."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ProviderError("unknown", provider, "input token count missing or invalid")
    return value


async def generate(provider: ChatProvider, request: GenerationRequest) -> tuple[str, Completed]:
    """Non-streaming generation: the full text and the completion event."""
    parts: list[str] = []
    completed: Completed | None = None
    async for event in provider.stream(request):
        if isinstance(event, TextDelta):
            parts.append(event.text)
        else:
            completed = event
    if completed is None:
        raise ProviderError("unknown", provider.name, "stream ended without a completion event")
    return "".join(parts), completed


def normalize_sdk_error(sdk: Any, provider: str, exc: Exception) -> ProviderError:
    """Map an official-SDK exception to a `ProviderError`.

    The Anthropic and OpenAI SDKs share these class names. Order matters: most specific
    first, and the timeout class is a subclass of the connection class.
    """
    detail = type(exc).__name__
    if isinstance(exc, sdk.AuthenticationError | sdk.PermissionDeniedError):
        return ProviderError("auth", provider, detail)
    if isinstance(exc, sdk.RateLimitError):
        return ProviderError("rate_limit", provider, detail)
    if isinstance(exc, sdk.NotFoundError | sdk.BadRequestError):
        return ProviderError("invalid_request", provider, detail)
    if isinstance(exc, sdk.APITimeoutError):
        return ProviderError("timeout", provider, detail)
    if isinstance(exc, sdk.APIConnectionError):
        return ProviderError("unavailable", provider, detail)
    if isinstance(exc, sdk.APIStatusError):
        status = int(getattr(exc, "status_code", 0))
        if status == 402:  # billing problem on the provider account
            return ProviderError("rate_limit", provider, f"{detail} {status}")
        kind: ErrorKind = "unavailable" if status >= 500 else "unknown"
        return ProviderError(kind, provider, f"{detail} {status}")
    return ProviderError("unknown", provider, detail)
