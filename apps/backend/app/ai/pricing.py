"""Model catalog and prices, loaded from a JSON file so they change without code changes.

A model without a price cannot be costed, so it cannot be used. Being in the catalog is
not enough to be selectable: the model's metadata must also be verified against the
provider's documentation (see `ModelVerification`).

The USD->EUR rate lives in the `currency` block and is resolved once per request by
`app.ai.fx`; the resolved rate is attached with `Catalog.with_fx()` before any cost is
computed. There is deliberately no default rate: an unresolved catalog cannot cost anything.
"""

import json
import math
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from app.ai.fx import FXRate
from app.ai.providers.base import Usage

DEFAULT_PRICING_FILE = Path(__file__).with_name("pricing.json")
CURRENCY = "EUR"
_MILLION = Decimal(1_000_000)
_CENT_FRACTION = Decimal("0.000001")
_LEGACY_KEY_MESSAGE = (
    "The pricing catalog uses the removed top-level 'usd_to_eur'. "
    "Replace it with a 'currency' block."
)
_UNRESOLVED_MESSAGE = "Catalog FX rate not resolved; call Catalog.with_fx() first."


VerificationState = Literal["verified", "unverified"]


class ModelVerification(BaseModel):
    """What has been checked about a model.

    `metadata` is documentary verification (ids, prices, limits and effort vocabulary
    reviewed against the provider's official documentation); it decides whether the model
    may be selected. `live_access` records whether a real call with the owner's key has
    succeeded; it is never implied by `metadata`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    metadata: VerificationState
    live_access: VerificationState
    last_checked_on: date | None
    source: str | None = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def _check_rules(self) -> "ModelVerification":
        """V3, V4 and V8. V1-V9 are the catalog integrity rules."""
        if self.metadata == "verified" and (self.last_checked_on is None or self.source is None):
            raise ValueError("Verified metadata needs last_checked_on and source (V3).")
        if self.live_access == "verified" and self.metadata != "verified":
            raise ValueError("live_access: verified requires metadata: verified (V4).")
        if self.source is not None:
            url = urlsplit(self.source)
            if url.scheme != "https" or not url.netloc:
                raise ValueError(f"source {self.source!r} must be an https:// URL (V8).")
        return self


class ModelPrice(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str = Field(min_length=1, max_length=100)
    label: str
    # USD per million tokens. Internal values: costing always uses them, but they are not
    # published for an unverified model.
    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(ge=0)
    # Both or neither. Without them the chat does not use the provider's prompt cache.
    cache_read_per_mtok: Decimal | None = Field(default=None, ge=0)
    cache_write_per_mtok: Decimal | None = Field(default=None, ge=0)
    supports_temperature: bool = False
    # V14: unknown for an unverified model. Completeness for verified models is not enforced.
    context_window_tokens: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)
    reasoning_efforts: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, min_length=1
    )
    default_reasoning_effort: str | None = Field(default=None, min_length=1)
    # Automatic routing does not exist yet; the field is required so V11 is explicit.
    auto_routable: bool
    verification: ModelVerification

    @model_validator(mode="after")
    def _default_effort_is_offered(self) -> "ModelPrice":
        if (self.cache_read_per_mtok is None) != (self.cache_write_per_mtok is None):
            raise ValueError(f"Model {self.id}: give both cache prices or neither.")
        efforts = self.reasoning_efforts
        # V7: the model's own list is its vocabulary; there is no global one.
        if efforts is not None and len(set(efforts)) != len(efforts):
            raise ValueError(f"Model {self.id}: reasoning_efforts has duplicates (V7).")
        # V6: the output is part of the context window.
        window, output = self.context_window_tokens, self.max_output_tokens
        if window is not None and output is not None and output > window:
            raise ValueError(
                f"Model {self.id}: max_output_tokens {output} exceeds context_window_tokens "
                f"{window} (V6)."
            )
        effort = self.default_reasoning_effort
        if effort is not None and (
            self.reasoning_efforts is None or effort not in self.reasoning_efforts
        ):
            raise ValueError(
                f"Model {self.id}: default_reasoning_effort {effort!r} is not one of its "
                "reasoning_efforts."
            )
        return self

    @property
    def caches(self) -> bool:
        return self.cache_write_per_mtok is not None


class TranscriptionPrice(BaseModel):
    """The model that turns speech into text. It is charged by the length of the audio."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    label: str
    per_minute: Decimal = Field(ge=0)  # USD
    verification: ModelVerification


class ProviderCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)
    label: str
    # No automatic routing exists; required so V11 can be checked.
    auto_routing: bool
    # Metadata only: long-context prices are not modelled.
    long_context_threshold_tokens: int | None = Field(default=None, gt=0)
    models: list[ModelPrice] = Field(min_length=1)
    transcription: TranscriptionPrice | None = None


class CurrencyBlock(BaseModel):
    """The manual USD->EUR rate. Ranges and precedence are enforced by `app.ai.fx`."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    base_usd_to_eur: Decimal | None
    as_of: date | None
    reference: str
    conservative_margin: Decimal


class Catalog(BaseModel):
    # Unknown top-level keys (such as "notes") are kept and never interpreted; keeping them
    # lets `_check_rules` see a legacy `usd_to_eur` key.
    model_config = ConfigDict(frozen=True, extra="allow")
    version: str = Field(min_length=1, max_length=40)
    currency: CurrencyBlock
    providers: dict[str, ProviderCatalog]

    # Attached by `with_fx()`; never parsed from the JSON document.
    _fx: FXRate | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check_rules(self) -> "Catalog":
        """Legacy key, V1, V9 and V11. An "after" validator on purpose: a "before" one would
        make pydantic re-parse JSON numbers as floats, changing the Decimal strings stored in
        usage snapshots (for example "4" would become "4.0")."""
        # Also enforced in load_catalog, which keeps the plain message for operators.
        if "usd_to_eur" in (self.model_extra or {}):
            raise ValueError(_LEGACY_KEY_MESSAGE)
        # V9: the version dates the prices stored in every usage snapshot.
        if not _is_iso_date(self.version):
            raise ValueError(f"Catalog version {self.version!r} must be a YYYY-MM-DD date (V9).")
        for provider_id, entry in self.providers.items():
            # V1: `find` returns the first match, so a duplicate id would hide the second.
            ids = [model.id for model in entry.models]
            duplicates = sorted({i for i in ids if ids.count(i) > 1})
            if duplicates:
                raise ValueError(
                    f"Provider {provider_id} lists model id(s) {', '.join(duplicates)} more "
                    "than once (V1)."
                )
            # V11: a provider without automatic routing has no automatically routable model.
            if entry.auto_routing:
                continue
            for model in entry.models:
                if model.auto_routable:
                    raise ValueError(
                        f"Model {provider_id}/{model.id} has auto_routable: true but provider "
                        f"{provider_id} has auto_routing: false (V11)."
                    )
        return self

    def is_verified(self, price: ModelPrice) -> bool:
        """Documentary verification only; says nothing about live API access."""
        return price.verification.metadata == "verified"

    def verified_models(self, provider: str) -> list[ModelPrice]:
        entry = self.providers.get(provider)
        return [m for m in entry.models if self.is_verified(m)] if entry else []

    def with_fx(self, fx: FXRate) -> "Catalog":
        """Return a copy carrying the resolved rate. The cached instance is left untouched."""
        resolved = self.model_copy()
        resolved._fx = fx
        return resolved

    @property
    def fx(self) -> FXRate:
        if self._fx is None:
            raise RuntimeError(_UNRESOLVED_MESSAGE)
        return self._fx

    @property
    def usd_to_eur(self) -> Decimal:
        """The effective rate. One rate, used by every cost path and shown to the user."""
        return self.fx.effective_rate

    def find(self, provider: str, model: str) -> ModelPrice | None:
        entry = self.providers.get(provider)
        return next((m for m in entry.models if m.id == model), None) if entry else None

    def cost(self, price: ModelPrice, usage: Usage) -> Decimal:
        """Cost in EUR of `usage` at `price`, converted at the resolved rate."""
        read, write = usage.cache_read_tokens, usage.cache_write_tokens
        read_price, write_price = price.cache_read_per_mtok, price.cache_write_per_mtok
        usd = (
            (usage.input_tokens - read - write) * price.input_per_mtok
            + read * (price.input_per_mtok if read_price is None else read_price)
            + write * (price.input_per_mtok if write_price is None else write_price)
            + Decimal(usage.output_tokens) * price.output_per_mtok
        ) / _MILLION
        return self._in_eur(usd)

    @property
    def transcription(self) -> tuple[str, TranscriptionPrice] | None:
        """The provider that turns speech into text, and its price. The first one, if several."""
        return next(
            ((name, p.transcription) for name, p in self.providers.items() if p.transcription), None
        )

    def transcription_cost(self, price: TranscriptionPrice, seconds: Decimal) -> Decimal:
        return self._in_eur(price.per_minute * seconds / 60)

    def _in_eur(self, usd: Decimal) -> Decimal:
        return (usd * self.usd_to_eur).quantize(_CENT_FRACTION, rounding=ROUND_HALF_UP)

    def transcription_snapshot(self, price: TranscriptionPrice) -> dict[str, Any]:
        return {
            "version": self.version,
            "per_minute_usd": str(price.per_minute),
            **self._fx_snapshot(),
        }

    def snapshot(self, price: ModelPrice) -> dict[str, Any]:
        """What a usage record stores, so an old cost can always be explained."""
        read, write = price.cache_read_per_mtok, price.cache_write_per_mtok
        return {
            "version": self.version,
            "input_per_mtok_usd": str(price.input_per_mtok),
            "output_per_mtok_usd": str(price.output_per_mtok),
            "cache_read_per_mtok_usd": None if read is None else str(read),
            "cache_write_per_mtok_usd": None if write is None else str(write),
            **self._fx_snapshot(),
        }

    def _fx_snapshot(self) -> dict[str, Any]:
        fx = self.fx
        return {
            "usd_to_eur": str(fx.effective_rate),
            "fx_source": fx.source,
            "fx_reference": fx.reference,
            "fx_as_of": fx.as_of.isoformat() if fx.as_of is not None else None,
            "fx_estimated": fx.estimated,
            "fx_stale": fx.stale,
            "fx_base_usd_to_eur": str(fx.base_rate),
            "fx_floor_applied": fx.floor_applied,
            "fx_margin": str(fx.margin),
        }


def _is_iso_date(value: str) -> bool:
    # fromisoformat alone also accepts forms such as "20261112".
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


@lru_cache
def load_catalog(path: str | None = None) -> Catalog:
    file = Path(path) if path else DEFAULT_PRICING_FILE
    raw = file.read_text(encoding="utf-8")
    document = json.loads(raw)
    if isinstance(document, dict) and "usd_to_eur" in document:
        raise ValueError(_LEGACY_KEY_MESSAGE)
    return Catalog.model_validate_json(raw)


def estimate_tokens(text: str) -> int:
    """A deliberately high estimate (about 3 characters per token) for budgeting.

    Used only before a request, and afterwards when a provider reports no usage. Such
    numbers are always stored as `estimated`, never as provider-confirmed.
    """
    return math.ceil(len(text) / 3)
