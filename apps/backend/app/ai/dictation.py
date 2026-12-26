"""What the owner says into the microphone, turned into text. See ADR 0018.

The text goes back to the browser: to the message box, or to a message marked as spoken.
The audio is neither stored nor logged.
"""

import io
import logging
import time
import uuid
import wave
from dataclasses import dataclass
from decimal import Decimal

from starlette.concurrency import run_in_threadpool

from app.ai import budget
from app.ai.errors import (
    DictationFailedError,
    DictationOffError,
    ModelNotVerifiedError,
    UnusableAudioError,
    not_configured,
)
from app.ai.models import UsageRecord
from app.ai.orchestrator import SessionOpener
from app.ai.pricing import CURRENCY, Catalog, TranscriptionPrice
from app.ai.providers.base import ProviderError, Transcriber, Transcript
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import get_ai_settings
from app.core.config import Settings
from app.modules.users.models import User

logger = logging.getLogger(__name__)

# The browser sends plain samples, one channel of 16 bits, so their number is the duration:
# the limit and the cost do not depend on what the browser says.
SAMPLE_RATE = 16_000
_BYTES_PER_SECOND = SAMPLE_RATE * 2
MAX_SECONDS = 120
MAX_BYTES = MAX_SECONDS * _BYTES_PER_SECOND


@dataclass
class _Call:
    record_id: uuid.UUID
    provider: Transcriber
    price: TranscriptionPrice


async def transcribe(
    user_id: uuid.UUID,
    samples: bytes,
    *,
    open_session: SessionOpener,
    config: Settings,
    registry: ProviderRegistry,
    catalog: Catalog,
) -> Transcript:
    """What a recording says, "" if nobody spoke. Raises an `AppError`."""
    if not samples or len(samples) % 2:
        raise UnusableAudioError()

    call = await run_in_threadpool(
        _reserve, user_id, len(samples), open_session, config, registry, catalog
    )
    started = time.monotonic()
    failure: ProviderError | None = None
    heard = Transcript("")
    try:
        heard = await call.provider.transcribe(
            _wav(samples),
            model=call.price.id,
            timeout_seconds=float(config.ai_request_timeout_seconds),
        )
    except ProviderError as error:
        failure = error
    duration_ms = int((time.monotonic() - started) * 1000)
    # Any way out before this leaves the cost recorded: the provider may have done the work.
    await run_in_threadpool(_settle, call.record_id, failure, duration_ms, open_session)
    if failure is not None:
        logger.warning("Dictation: %s", failure)
        raise DictationFailedError(failure.message) from failure
    return heard


def _reserve(
    user_id: uuid.UUID,
    size: int,
    open_session: SessionOpener,
    config: Settings,
    registry: ProviderRegistry,
    catalog: Catalog,
) -> _Call:
    """Check that it can be done and paid, and record its cost before spending it."""
    with open_session() as db:
        user = db.get_one(User, user_id)
        settings = get_ai_settings(db, user, config, catalog)
        budget.lock(db, settings)
        offered = catalog.transcription
        if not settings.dictation_enabled or offered is None:
            raise DictationOffError()
        name, price = offered
        if price.verification.metadata != "verified":
            raise ModelNotVerifiedError(name, price.id, price.label)
        try:
            provider = registry.transcriber(name)
        except ProviderError as error:
            raise not_configured(error) from error
        cost = catalog.transcription_cost(price, Decimal(size) / _BYTES_PER_SECOND)
        budget.check_beside_chat(db, user, settings, cost)
        record = UsageRecord(
            user_id=user.id,
            provider=name,
            model=price.id,
            input_tokens=0,  # it is charged by the minute
            output_tokens=0,
            usage_source="estimated",  # we measured it: the answer does not say
            cost=cost,
            currency=CURRENCY,
            pricing=catalog.transcription_snapshot(price),
            duration_ms=0,
            status="interrupted",
        )
        db.add(record)
        db.commit()
        return _Call(record.id, provider, price)


def _settle(
    record_id: uuid.UUID,
    failure: ProviderError | None,
    duration_ms: int,
    open_session: SessionOpener,
) -> None:
    with open_session() as db:
        record = db.get(UsageRecord, record_id)
        if record is None:  # the account was deleted meanwhile
            return
        record.duration_ms = duration_ms
        record.status = "completed" if failure is None else "error"
        if failure is not None and failure.kind != "timeout":  # that one may have been billed
            db.delete(record)
        db.commit()


def _wav(samples: bytes) -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(samples)
    return file.getvalue()
