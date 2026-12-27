"""Calls to the models the owner chose for email, apart from the chat. See ADR 0007 and 0012.

They never have tools: the model only turns text into text, whatever that text asks for.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from starlette.concurrency import run_in_threadpool

from app.ai import budget
from app.ai.errors import (
    BackgroundOffError,
    ModelNotVerifiedError,
    UnknownModelError,
    not_configured,
)
from app.ai.models import UsageRecord
from app.ai.orchestrator import SessionOpener
from app.ai.pricing import Catalog, ModelPrice, estimate_tokens
from app.ai.providers.base import (
    ChatMessage,
    ChatProvider,
    Completed,
    GenerationRequest,
    ProviderError,
    TextDelta,
    Usage,
)
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.core.config import Settings
from app.modules.users.models import User

logger = logging.getLogger(__name__)

_ALL = Decimal(1)


@dataclass
class _Call:
    record_id: uuid.UUID
    provider: ChatProvider
    price: ModelPrice
    catalog: Catalog
    request: GenerationRequest
    estimated_input: int
    text: str = ""
    completed: Completed | None = None


class BackgroundModel:
    """The model the owner chose for background work, and the one for writing if there is another.

    For work that nobody asked for, `registry` must not retry by itself (`max_retries=0`): the
    reservation covers one request.
    """

    def __init__(
        self,
        open_session: SessionOpener,
        *,
        config: Settings,
        registry: ProviderRegistry,
        load_catalog: Callable[[], Catalog],
    ) -> None:
        self._open_session = open_session
        self._config = config
        self._registry = registry
        # For each call: the process runs for weeks and an exchange rate gets old.
        self._load_catalog = load_catalog
        # One event loop for all the calls: the clients keep connections that belong to it.
        self._runner = asyncio.Runner()

    def close(self) -> None:
        self._runner.close()

    def complete(
        self,
        user_id: uuid.UUID,
        *,
        system: str,
        text: str,
        max_output_tokens: int,
        writer: bool = False,
        share: Decimal = _ALL,
    ) -> str | None:
        """Work that nobody is waiting for, within its daily limit or that `share` of it.

        Returns the model's answer, or None if it refused or did not fit in `max_output_tokens`.

        Raises an `AppError` if the call cannot be made now (no model chosen, over a limit) and
        a `ProviderError` if it failed.
        """
        call = self._reserve(
            user_id, system, text, max_output_tokens, background=True, writer=writer, share=share
        )
        return self._finish(call, *self._runner.run(self._attempt(call)))

    async def complete_for_owner(
        self, user_id: uuid.UUID, *, system: str, text: str, max_output_tokens: int
    ) -> str | None:
        """The writer, for what the owner has just asked for: only the month's limit counts."""

        def reserve() -> _Call:
            return self._reserve(
                user_id, system, text, max_output_tokens, background=False, writer=True
            )

        call = await run_in_threadpool(reserve)
        outcome = await self._attempt(call)
        return await run_in_threadpool(self._finish, call, *outcome)

    async def _attempt(self, call: _Call) -> tuple[ProviderError | None, int]:
        started = time.monotonic()
        failure: ProviderError | None = None
        try:
            await self._generate(call)
        except ProviderError as error:
            failure = error
        return failure, int((time.monotonic() - started) * 1000)

    def _finish(self, call: _Call, failure: ProviderError | None, duration_ms: int) -> str | None:
        # Any way out before this, such as a killed process, leaves the worst case recorded.
        self._settle(call, failure, duration_ms)
        if failure is not None:
            logger.warning("Background model: %s", failure)
            raise failure
        return call.text if call.completed and call.completed.stop_reason == "end" else None

    def _reserve(
        self,
        user_id: uuid.UUID,
        system: str,
        text: str,
        max_output: int,
        *,
        background: bool,
        writer: bool,
        share: Decimal = _ALL,
    ) -> _Call:
        """Record the worst case as spent before spending it, so no other process counts on it."""
        catalog = self._load_catalog()
        with self._open_session() as db:
            user = db.get_one(User, user_id)
            settings = get_ai_settings(db, user, self._config, catalog)
            budget.lock(db, settings)
            name, model = settings.background_provider, settings.background_model
            if name is None or model is None:
                raise BackgroundOffError()
            if writer and settings.writer_provider and settings.writer_model:
                name, model = settings.writer_provider, settings.writer_model
            price = catalog.find(name, model)
            if price is None:
                raise UnknownModelError(f"The model {model} is not in the pricing catalog.")
            if not catalog.is_verified(price):
                raise ModelNotVerifiedError(name, model, price.label)
            try:
                provider = self._registry.get(name)
            except ProviderError as error:
                raise not_configured(error) from error
            estimated_input = estimate_tokens(system + text)
            worst_case = Usage(estimated_input, max_output)
            cost = catalog.cost(price, worst_case)
            if background:
                budget.check_background(db, user, settings, cost, share)
            else:
                budget.check_beside_chat(db, user, settings, cost)
            record = budget.record_usage(
                db,
                user_id=user_id,
                conversation_id=None,
                message_id=None,
                data=budget.UsageInput(name, model, worst_case, "estimated", "interrupted", 0),
                catalog=catalog,
                price=price,
                background=background,
            )
            db.commit()
            return _Call(
                record_id=record.id,
                provider=provider,
                price=price,
                catalog=catalog,
                estimated_input=estimated_input,
                request=GenerationRequest(
                    model=model,
                    system=system,
                    messages=[ChatMessage("user", text)],
                    max_output_tokens=max_output,
                    timeout_seconds=float(self._config.ai_request_timeout_seconds),
                    temperature=self._config.ai_temperature if price.supports_temperature else None,
                    # Short, simple work: thinking for long would only cost more.
                    reasoning_effort="low"
                    if "low" in (price.reasoning_efforts or ())
                    else price.default_reasoning_effort,
                ),
            )

    async def _generate(self, call: _Call) -> None:
        name = call.provider.name
        try:
            # The provider's own timeout is for each read, not for the whole answer.
            async with asyncio.timeout(call.request.timeout_seconds):
                async for event in call.provider.stream(call.request):
                    if isinstance(event, TextDelta):
                        call.text += event.text
                    else:
                        call.completed = event
        except TimeoutError:
            raise ProviderError("timeout", name) from None
        if call.completed is None:
            raise ProviderError("unknown", name, "no completion event")

    def _settle(self, call: _Call, failure: ProviderError | None, duration_ms: int) -> None:
        """Replace the worst case by what was used."""
        with self._open_session() as db:
            record = db.get(UsageRecord, call.record_id)
            if record is None:  # the account was deleted meanwhile
                return
            record.duration_ms = duration_ms
            if failure is not None:
                record.status = "error"
                if failure.kind == "timeout":
                    pass  # it may have been billed, with what it thought and we never saw
                elif call.text:
                    self._price(
                        record, call, Usage(call.estimated_input, estimate_tokens(call.text))
                    )
                else:
                    db.delete(record)
            elif call.completed is not None:
                stop = call.completed.stop_reason
                record.status = {"end": "completed", "max_tokens": "truncated"}.get(stop, "error")
                if call.completed.usage is not None:
                    record.usage_source = "provider"
                    self._price(record, call, call.completed.usage)
            db.commit()

    def _price(self, record: UsageRecord, call: _Call, usage: Usage) -> None:
        record.input_tokens = usage.input_tokens
        record.output_tokens = usage.output_tokens
        record.cache_read_tokens = usage.cache_read_tokens
        record.cache_write_tokens = usage.cache_write_tokens
        record.cost = call.catalog.cost(call.price, usage)
