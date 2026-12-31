"""One chat turn: validate, build context, call the provider, stream, persist, account.

A turn has two halves:

- `prepare_turn` (synchronous, short): every check that can refuse the request, then
  the user message is stored and committed. Failures here are ordinary API errors.
- `run_turn` (async generator): streams provider output as events, then stores the
  assistant message and the usage record in a fresh, short database session. No
  database connection is held while the model is generating.

`run_turn` is written as a small graph: an explicit `TurnState`, two nodes
(`_call_model`, `_run_tools`) and one conditional edge (`_next_tool_request`). The loop that
drives it is plain Python.
"""

import json
import logging
import threading
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.ai import budget
from app.ai.context import (
    MAX_RELATED,
    MEMORY_CONTEXT_DIVISOR,
    SPOKEN_NOTE,
    build_context,
    is_spoken,
    local_date,
    related_note,
    select_memories,
    system_prompt,
)
from app.ai.errors import (
    AiRateLimitedError,
    GenerationInProgressError,
    ModelNotVerifiedError,
    NothingToAnswerError,
    UnknownModelError,
    not_configured,
)
from app.ai.models import AiSettings, Approval, AssistantAction
from app.ai.pricing import Catalog, ModelPrice, estimate_tokens
from app.ai.providers.base import (
    ChatProvider,
    Completed,
    GenerationRequest,
    ProviderError,
    TextDelta,
    ToolRound,
    Usage,
)
from app.ai.providers.registry import ProviderRegistry
from app.ai.providers.transport import longest_call_seconds
from app.ai.schemas import UsageOut
from app.ai.settings_service import get_ai_settings
from app.ai.tools import (
    MAX_CALLS_PER_ROUND,
    MAX_TOOL_ROUNDS,
    RESULT_MAX_CHARS,
    calendar_enabled,
    email_enabled,
    run_tools,
    tool_specs,
)
from app.core.config import Settings, get_settings
from app.modules.auth.rate_limit import LoginRateLimiter
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation, Message
from app.modules.conversations.schemas import ConversationOut, MessageOut
from app.modules.memories.service import matching_memories, pinned_contents
from app.modules.users.models import User
from app.modules.users.service import get_settings_for

logger = logging.getLogger(__name__)

SessionOpener = Callable[[], AbstractContextManager[Session]]
Event = tuple[str, dict[str, Any]]

# How much history is loaded before the character budget is applied.
_HISTORY_LIMIT = 200

# How long a reply may stay silent, and twice this in all. A model that thinks a lot says nothing
# for minutes, and the owner can stop it; other work keeps AI_REQUEST_TIMEOUT_SECONDS.
CHAT_TIMEOUT_SECONDS = 600.0


def _worst_case_usage(estimated_input_tokens: int, max_output_tokens: int, cache: bool) -> Usage:
    """The most one turn can use: every allowed call, each re-sending what came before.

    A turn makes at most MAX_TOOL_ROUNDS + 1 provider calls. Each later call also carries
    the previous output and the largest possible tool results. Cost is linear in tokens, so
    the sum can be priced as one usage. With caching, any input token may be a cache write,
    which costs more than plain input.
    """
    calls = MAX_TOOL_ROUNDS + 1
    carried = max_output_tokens + estimate_tokens("x" * (RESULT_MAX_CHARS * MAX_CALLS_PER_ROUND))
    total = sum(estimated_input_tokens + i * carried for i in range(calls))
    return Usage(total, max_output_tokens * calls, cache_write_tokens=total if cache else 0)


# --- throttling ---------------------------------------------------------------------


@lru_cache
def get_request_limiter() -> LoginRateLimiter:
    # The login limiter is a generic sliding-window counter; here every request counts.
    return LoginRateLimiter(get_settings().ai_requests_per_minute, 60)


def check_request_rate(user_id: uuid.UUID) -> None:
    wait = get_request_limiter().retry_after(f"ai:{user_id}")
    if wait:
        raise AiRateLimitedError(
            "Too many requests to the assistant. Try again shortly.",
            headers={"Retry-After": str(wait)},
        )


def count_request(user_id: uuid.UUID) -> None:
    get_request_limiter().record_failure(f"ai:{user_id}")


class _ActiveTurns:
    """At most one generation per user at a time (single process, like the limiter)."""

    def __init__(self) -> None:
        self._started: dict[uuid.UUID, float] = {}
        self._lock = threading.Lock()

    def acquire(self, user_id: uuid.UUID, stale_after: float) -> None:
        now = time.monotonic()
        with self._lock:
            started = self._started.get(user_id)
            # A slot that outlived any possible request was leaked; reclaim it.
            if started is not None and now - started < stale_after:
                raise GenerationInProgressError(
                    "A reply is already being generated. Wait for it to finish or stop it."
                )
            self._started[user_id] = now

    def release(self, user_id: uuid.UUID) -> None:
        with self._lock:
            self._started.pop(user_id, None)


active_turns = _ActiveTurns()


def longest_turn_seconds() -> float:
    """After this, a turn that is still open was lost, not slow."""
    calls = MAX_TOOL_ROUNDS + 1
    return calls * longest_call_seconds(CHAT_TIMEOUT_SECONDS) + 60


# --- prepare ------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedTurn:
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    provider: ChatProvider
    price: ModelPrice
    catalog: Catalog
    request: GenerationRequest
    estimated_input_tokens: int
    thresholds: list[int]
    started_payload: dict[str, Any]
    provenance: str  # of the message itself: what is only heard is not the owner's for sure
    started: float  # when the message arrived, on the monotonic clock


def prepare_turn(
    db: Session,
    user: User,
    conversation_id: uuid.UUID,
    content: str | None,
    *,
    spoken: bool = False,
    config: Settings,
    registry: ProviderRegistry,
    catalog: Catalog,
) -> PreparedTurn:
    started = time.monotonic()
    conversation = conversations.get_conversation(db, user, conversation_id)
    settings = get_ai_settings(db, user, config, catalog)
    budget.lock(db, settings)

    recent = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(_HISTORY_LIMIT)
    ).all()
    history: list[Message] = list(reversed(recent))
    if content is not None:
        # Not added to the session yet: nothing is stored until every check has passed.
        history.append(Message(role="user", content=content, status="completed", spoken=spoken))

    heard = is_spoken(history)
    provider_id, model = settings.provider, settings.model
    if heard and settings.talk_provider and settings.talk_model:
        provider_id, model = settings.talk_provider, settings.talk_model
    price = catalog.find(provider_id, model)
    if price is None:
        raise UnknownModelError(
            f"The selected model ({model}) is not in the pricing catalog. "
            "Choose another model in Settings."
        )
    if not catalog.is_verified(price):
        # Refused before the provider registry is touched; no other model is ever tried.
        raise ModelNotVerifiedError(provider_id, model, price.label)
    try:
        provider = registry.get(provider_id)
    except ProviderError as exc:
        raise not_configured(exc) from exc

    check_request_rate(user.id)

    # Memories and history share AI_CONTEXT_MAX_CHARS; memories take at most their share.
    max_chars = config.ai_context_max_chars
    share = max_chars // MEMORY_CONTEXT_DIVISOR
    pinned = select_memories(pinned_contents(db, user), share)
    # Only the owner's own words look for memories, never what a tool or an email says.
    asked = next((m.content for m in reversed(history) if m.role == "user"), "")
    related = matching_memories(db, user, asked, pinned=False)[:MAX_RELATED]
    # The pinned ones fit already, so they are all kept, and first.
    memories = select_memories([*pinned, *(m.content for m in related)], share)
    context = build_context(history, max_chars - sum(len(m) for m in memories))
    if not context or context[-1].role != "user":
        raise NothingToAnswerError("There is no unanswered message to reply to.")
    notes = [related_note(memories[len(pinned) :]), SPOKEN_NOTE if heard else ""]
    context[-1] = replace(context[-1], aside="\n\n".join(filter(None, notes)))

    calendar = calendar_enabled(user)
    email = email_enabled(db, user)
    tools = tool_specs(calendar=calendar, email=email)
    day, zone = local_date(get_settings_for(db, user.id).timezone)
    system = system_prompt(
        user.display_name,
        pinned,
        today=f"{day.isoformat()} ({zone})",
        calendar=calendar,
        email=email,
        personality=settings.personality,
    )
    tools_text = json.dumps([(t.name, t.description, t.parameters) for t in tools])
    estimated_input = estimate_tokens(
        system + tools_text + "".join(m.content + m.aside for m in context)
    )
    worst_case = catalog.cost(
        price, _worst_case_usage(estimated_input, settings.max_output_tokens, price.caches)
    )
    budget.check_request(db, user, settings, worst_case)
    efforts = price.reasoning_efforts or ()
    effort = settings.reasoning_effort
    if heard and efforts:
        effort = efforts[0]  # somebody waits in silence, so it thinks as little as it can
    elif effort not in efforts:
        effort = price.default_reasoning_effort
    # If the reply never starts, this runs out by itself.
    budget.reserve_chat(settings, worst_case, timedelta(seconds=longest_turn_seconds()))

    count_request(user.id)
    user_message = (
        conversations.add_message(db, conversation, role="user", content=content, spoken=spoken)
        if content is not None
        else None
    )
    db.commit()

    return PreparedTurn(
        user_id=user.id,
        conversation_id=conversation.id,
        provider=provider,
        price=price,
        catalog=catalog,
        request=GenerationRequest(
            model=model,
            system=system,
            messages=context,
            max_output_tokens=settings.max_output_tokens,
            timeout_seconds=CHAT_TIMEOUT_SECONDS,
            temperature=config.ai_temperature if price.supports_temperature else None,
            reasoning_effort=effort,
            tools=tools,
            cache=price.caches,
        ),
        estimated_input_tokens=estimated_input,
        thresholds=config.ai_warning_threshold_list,
        started_payload={
            "conversation": ConversationOut.model_validate(conversation).model_dump(mode="json"),
            "user_message": MessageOut.model_validate(user_message).model_dump(mode="json")
            if user_message is not None
            else None,
            "provider": provider_id,
            "model": model,
        },
        provenance="voice" if heard else "owner",
        started=started,
    )


# --- run ----------------------------------------------------------------------------


@dataclass
class _Call:
    """One provider call of a turn, kept for accounting."""

    estimated_input_tokens: int
    reached: bool = False  # the provider was contacted
    text: str = ""
    completed: Completed | None = None
    timed_out: bool = False
    duration_ms: int = 0


def _usage_of(call: _Call, status: str, max_output_tokens: int) -> tuple[Usage | None, str]:
    """What to record for one call, and whether the numbers are `provider` or `estimated`."""
    if call.completed is not None and call.completed.usage is not None:
        return call.completed.usage, "provider"
    if call.timed_out:
        # It may have been billed, with all that it thought and we never saw.
        return Usage(call.estimated_input_tokens, max_output_tokens), "estimated"
    if not call.reached or (status == "error" and not call.text):
        # The provider was never reached, or failed before producing anything:
        # there is nothing to account for.
        return None, ""
    # No usage was reported (cancelled or broken stream). The provider may still bill for
    # it, so record a clearly labelled estimate instead of nothing.
    return Usage(call.estimated_input_tokens, estimate_tokens(call.text)), "estimated"


@dataclass
class TurnState:
    """Everything a turn accumulates while it runs: the state the graph nodes share.

    It lives only in memory for the length of one turn. Only the final text and the usage
    records are stored, by `_finalize`.
    """

    provenance: str  # "owner", or the external content the turn has read, until it ends
    parts: list[str] = field(default_factory=list)  # the reply text, across calls
    calls: list[_Call] = field(default_factory=list)
    rounds: list[ToolRound] = field(default_factory=list)
    # What later calls re-send, to estimate their input if usage is not reported.
    carried: str = ""
    action_ids: list[uuid.UUID] = field(default_factory=list)  # writes this turn committed
    approval_ids: list[uuid.UUID] = field(default_factory=list)  # and those left waiting
    first_text: float | None = None  # when the first word came, on the monotonic clock
    tools_ms: int = 0

    @property
    def text(self) -> str:
        # Without the separation that goes before a lookup, if no answer came after it.
        return "".join(self.parts).removesuffix("\n\n")


async def _call_model(turn: PreparedTurn, state: TurnState) -> AsyncGenerator[Event, None]:
    """Node: one provider call, streaming its text as `content_delta` events.

    The last call a turn may make (after MAX_TOOL_ROUNDS tool rounds) can only answer in text.
    """
    last_call = len(state.calls) == MAX_TOOL_ROUNDS
    request = replace(turn.request, tool_rounds=tuple(state.rounds), allow_tool_calls=not last_call)
    call = _Call(turn.estimated_input_tokens + estimate_tokens(state.carried), reached=True)
    state.calls.append(call)
    started = time.monotonic()
    try:
        async for event in turn.provider.stream(request):
            if isinstance(event, TextDelta):
                if state.first_text is None:
                    state.first_text = time.monotonic()
                state.parts.append(event.text)
                call.text += event.text
                yield "content_delta", {"text": event.text}
            else:
                call.completed = event
    except ProviderError as error:
        call.timed_out = error.kind == "timeout"
        raise
    finally:
        call.duration_ms = int((time.monotonic() - started) * 1000)


def _next_tool_request(turn: PreparedTurn, state: TurnState) -> Completed | None:
    """Edge after `_call_model`: the tool request to run next, or None when the reply is done.

    Bounded by construction: a turn never makes more calls than the budget check priced,
    whatever the model does.
    """
    completed = state.calls[-1].completed
    if completed is None:
        raise ProviderError("unknown", turn.provider.name, "no completion event")
    if completed.stop_reason != "tool_calls":
        return None
    if len(state.calls) > MAX_TOOL_ROUNDS:
        raise ProviderError("unknown", turn.provider.name, "tool call after the limit")
    return completed


async def _run_tools(
    turn: PreparedTurn, state: TurnState, request: Completed, open_session: SessionOpener
) -> list[Event]:
    """Node: run one round of the tools the model asked for.

    Returns the `action` events for the writes the round committed and the `approval` events
    for those it left waiting for the owner.
    """
    started = time.monotonic()
    outcome = await run_in_threadpool(
        run_tools,
        open_session,
        turn.user_id,
        request.tool_calls,
        turn.conversation_id,
        state.provenance,
    )
    state.tools_ms += int((time.monotonic() - started) * 1000)
    state.provenance = outcome.provenance
    results = outcome.results
    state.rounds.append(ToolRound(items=request.continuation, results=results))
    state.carried += (
        state.calls[-1].text
        + "".join(c.arguments for c in request.tool_calls)
        + "".join(r.output for r in results)
    )
    state.action_ids.extend(a.id for a in outcome.actions)
    state.approval_ids.extend(a.id for a in outcome.approvals)
    return [
        *(("action", a.model_dump(mode="json")) for a in outcome.actions),
        *(("approval", a.model_dump(mode="json")) for a in outcome.approvals),
    ]


def _finalize(
    turn: PreparedTurn,
    open_session: SessionOpener,
    *,
    text: str,
    calls: list[_Call],
    status: str,
    action_ids: Sequence[uuid.UUID] = (),
    approval_ids: Sequence[uuid.UUID] = (),
    on_stored: Callable[[], None] = lambda: None,
) -> dict[str, Any]:
    """Store the assistant message and one usage record per provider call.

    `on_stored` runs right after the commit, so a caller can tell a write that failed
    before committing from one that failed afterwards.
    """
    with open_session() as db:
        # First: `prepare_turn` also locks the settings before the conversation.
        budget.release_chat(db, turn.user_id)
        conversation = db.get(Conversation, turn.conversation_id)
        message = (
            conversations.add_message(
                db, conversation, role="assistant", content=text, status=status
            )
            if text and conversation is not None
            else None
        )
        if message is not None and approval_ids:
            db.execute(
                update(Approval)
                .where(Approval.id.in_(approval_ids), Approval.user_id == turn.user_id)
                .values(message_id=message.id)
            )
            # Those approved before the reply ended already made their change.
            approved = select(Approval.action_id).where(
                Approval.id.in_(approval_ids), Approval.action_id.is_not(None)
            )
            action_ids = [*action_ids, *(a for a in db.scalars(approved) if a is not None)]
        if message is not None and action_ids:
            # The cards belong to this reply; same transaction as the message.
            db.execute(
                update(AssistantAction)
                .where(AssistantAction.id.in_(action_ids), AssistantAction.user_id == turn.user_id)
                .values(message_id=message.id)
            )
        records = []
        for index, call in enumerate(calls):
            # Calls before the last one ended by asking for tools: they completed.
            call_status = status if index == len(calls) - 1 else "completed"
            usage, source = _usage_of(call, call_status, turn.request.max_output_tokens)
            if usage is None:
                continue
            records.append(
                budget.record_usage(
                    db,
                    user_id=turn.user_id,
                    conversation_id=conversation.id if conversation is not None else None,
                    message_id=message.id if message is not None else None,
                    data=budget.UsageInput(
                        provider=turn.provider.name,
                        model=turn.request.model,
                        usage=usage,
                        source=source,
                        status=call_status,
                        duration_ms=call.duration_ms,
                    ),
                    catalog=turn.catalog,
                    price=turn.price,
                )
            )
        db.commit()
        on_stored()

        user = db.get(User, turn.user_id)
        settings = db.get(AiSettings, turn.user_id)
        summary = (
            budget.summarize(
                db, user, settings, turn.thresholds, fx_estimated=turn.catalog.fx.estimated
            ).model_dump(mode="json")
            if user is not None and settings is not None
            else None
        )
        return {
            "message": MessageOut.model_validate(message).model_dump(mode="json")
            if message is not None
            else None,
            "usages": [UsageOut.model_validate(r).model_dump(mode="json") for r in records],
            "budget": summary,
        }


def _log_times(turn: PreparedTurn, state: TurnState, status: str) -> None:
    """Where the time of a reply went, to see what makes the owner wait. Never what it says."""

    def since_start(moment: float) -> int:
        return int((moment - turn.started) * 1000)

    logger.info(
        "Reply %s: first word %s ms, total %d ms, model calls %s ms, tools %d ms",
        status,
        "-" if state.first_text is None else since_start(state.first_text),
        since_start(time.monotonic()),
        [call.duration_ms for call in state.calls],
        state.tools_ms,
    )


async def run_turn(turn: PreparedTurn, open_session: SessionOpener) -> AsyncGenerator[Event, None]:
    """Stream one reply as `(event, payload)` pairs.

    Events: `message_started`, `content_delta`*, `action`* (one per write a tool round
    committed, before the next text) and `approval`* (one per write left waiting for the
    owner), then `usage` (one per recorded provider call) and
    exactly one of `message_completed` or `error`. If the consumer goes away
    mid-stream, the partial reply is stored as `interrupted` and nothing further is emitted.

    When the model asks for tools, CIELITH runs them and calls the provider
    again, at most MAX_TOOL_ROUNDS times; the last call may only answer in text. The user
    sees one reply: its text across calls, stored as one message.
    """
    state = TurnState(turn.provenance)
    error: ProviderError | None = None
    result: dict[str, Any] | None = None
    stored = False  # the final write has committed
    # The final write was handed to a worker thread. Cancelling the stream does not stop
    # that thread, so it must not be written a second time as "interrupted".
    handed_off = False

    def mark_stored() -> None:
        nonlocal stored
        stored = True

    def finalize(status: str) -> dict[str, Any]:
        return _finalize(
            turn,
            open_session,
            text=state.text,
            calls=state.calls,
            status=status,
            action_ids=state.action_ids,
            approval_ids=state.approval_ids,
            on_stored=mark_stored,
        )

    try:
        yield "message_started", turn.started_payload
        try:
            # The graph: call_model -> (run_tools -> call_model)* -> end.
            while True:
                async for event in _call_model(turn, state):
                    yield event
                request = _next_tool_request(turn, state)
                if request is None:
                    break
                if state.calls[-1].text:
                    # Between this text and the answer. It goes before the lookup, so a voice
                    # knows that the sentence is over and reads it while the lookup runs.
                    state.parts.append("\n\n")
                    yield "content_delta", {"text": "\n\n"}
                for event in await _run_tools(turn, state, request, open_session):
                    yield event
        except ProviderError as exc:
            error = exc
        except Exception:
            # Not a provider failure we know how to describe. Log it, tell the user little.
            logger.exception("Unexpected failure while streaming a reply")
            error = ProviderError("unknown", turn.provider.name)

        completed = state.calls[-1].completed if state.calls else None
        if error is not None:
            logger.warning("Provider error: %s", error)
            status = "error"
        elif completed is not None and completed.stop_reason == "refusal":
            status = "error"
        elif completed is not None and completed.stop_reason == "max_tokens":
            status = "truncated"
        else:
            status = "completed"
        handed_off = True
        try:
            result = await run_in_threadpool(finalize, status)
            _log_times(turn, state, status)
        except Exception:
            # The write itself failed: store the turn below only if nothing was committed.
            handed_off = stored
            raise
    finally:
        if result is None and not handed_off:
            # Cancelled (client disconnected or pressed stop) before the turn was stored.
            # Awaiting is not safe during cancellation, so this short write is synchronous.
            try:
                finalize("interrupted")
            except Exception:
                logger.exception("Could not store an interrupted reply")
        active_turns.release(turn.user_id)

    for usage in result["usages"]:
        yield "usage", usage
    if error is not None:
        yield (
            "error",
            {
                "code": f"provider_{error.kind}",
                "message": error.message,
                "retryable": error.retryable,
                "message_saved": result["message"],
                "budget": result["budget"],
            },
        )
    elif status == "error":
        yield (
            "error",
            {
                "code": "refused",
                "message": "The model declined to answer this request.",
                "retryable": False,
                "message_saved": result["message"],
                "budget": result["budget"],
            },
        )
    else:
        yield (
            "message_completed",
            {
                "message": result["message"],
                "truncated": status == "truncated",
                "budget": result["budget"],
            },
        )
