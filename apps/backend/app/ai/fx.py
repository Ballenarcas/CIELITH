"""Resolve the single USD->EUR rate that every cost in CIELITH uses.

The resolver is pure: the caller reads the environment and the catalog and passes them in,
together with the current calendar date, and receives either one effective rate (plus the
evidence needed to explain it later) or a configuration error. Nothing here touches the
environment, the clock, files, the database or the network, so a stored cost can always be
recomputed from the values that were recorded with it.

Two conservative rules keep a cost from ever being understated:

* an undated, stale or missing rate is treated as an estimate and its base is floored at
  parity (1.0 EUR per USD);
* a conservative margin is always applied, exactly once.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final, Literal

FXSource = Literal["environment", "catalog", "parity_fallback"]

# Sanity range for a manually entered rate, in EUR per USD (owner decision, 2026-11-12).
MIN_RATE: Final[Decimal] = Decimal("0.5")
MAX_RATE: Final[Decimal] = Decimal("2.0")
MIN_MARGIN: Final[Decimal] = Decimal("0")
MAX_MARGIN: Final[Decimal] = Decimal("0.5")
MIN_MAX_AGE_DAYS: Final[int] = 1
MAX_MAX_AGE_DAYS: Final[int] = 365
MAX_REFERENCE_LENGTH: Final[int] = 200
PARITY_RATE: Final[Decimal] = Decimal("1")

ENV_REFERENCE: Final[str] = "environment variable AI_USD_TO_EUR"
PARITY_REFERENCE: Final[str] = "parity fallback: no exchange rate configured"

_RATE_PROBLEM: Final[str] = "must be between 0.5 and 2.0 EUR per USD."
_MARGIN_PROBLEM: Final[str] = "must be between 0 and 0.5."
_MAX_AGE_PROBLEM: Final[str] = "must be between 1 and 365."
_FUTURE_PROBLEM: Final[str] = "cannot be in the future."
_REFERENCE_PROBLEM: Final[str] = "must be a non-empty text of at most 200 characters."


@dataclass(frozen=True, slots=True)
class FXConfig:
    """Already-resolved inputs. Built by the caller; fx.py reads nothing itself."""

    env_rate: Decimal | None
    env_as_of: date | None
    env_margin: Decimal | None
    max_age_days: int
    catalog_rate: Decimal | None
    catalog_as_of: date | None
    catalog_reference: str
    catalog_margin: Decimal


@dataclass(frozen=True, slots=True)
class FXRate:
    """The one rate plus what is needed to explain it."""

    source: FXSource
    reference: str
    base_rate: Decimal
    as_of: date | None
    age_days: int | None
    max_age_days: int
    stale: bool
    estimated: bool
    floor_applied: bool
    margin: Decimal
    effective_rate: Decimal


class FXConfigError(ValueError):
    """Invalid FX configuration. `field` names the environment variable or catalog key."""

    field: str

    def __init__(self, field: str, problem: str) -> None:
        super().__init__(f"{field} {problem}")
        self.field = field


def resolve_fx_rate(config: FXConfig, *, today: date) -> FXRate:
    """Select the base rate, age it, floor it if it is an estimate and apply the margin."""
    _check_today(today)
    _validate(config, today)

    source: FXSource
    base_rate: Decimal
    as_of: date | None
    reference: str
    if config.env_rate is not None:
        source, base_rate, as_of, reference = (
            "environment",
            config.env_rate,
            config.env_as_of,
            ENV_REFERENCE,
        )
    elif config.catalog_rate is not None:
        source, base_rate, as_of, reference = (
            "catalog",
            config.catalog_rate,
            config.catalog_as_of,
            config.catalog_reference,
        )
    else:
        source, base_rate, as_of, reference = (
            "parity_fallback",
            PARITY_RATE,
            None,
            PARITY_REFERENCE,
        )

    age_days = (today - as_of).days if as_of is not None else None
    stale = age_days is not None and age_days > config.max_age_days
    estimated = source == "parity_fallback" or as_of is None or stale

    safe_base = max(base_rate, PARITY_RATE) if estimated else base_rate
    margin = config.env_margin if config.env_margin is not None else config.catalog_margin

    return FXRate(
        source=source,
        reference=reference,
        base_rate=base_rate,
        as_of=as_of,
        age_days=age_days,
        max_age_days=config.max_age_days,
        stale=stale,
        estimated=estimated,
        floor_applied=safe_base != base_rate,
        margin=margin,
        effective_rate=safe_base * (1 + margin),
    )


def _check_today(today: date) -> None:
    # A datetime is a date subclass; accepting one would silently use a time as a calendar day.
    if isinstance(today, datetime) or not isinstance(today, date):
        raise TypeError("today must be a calendar date (datetime.date), not a datetime.datetime.")


def _validate(config: FXConfig, today: date) -> None:
    """Validate every field, including the sources that will not be selected.

    The order is the contract's: the first failure is the one reported. No value is
    corrected, clamped or replaced by another source.
    """
    _check_rate("AI_USD_TO_EUR", config.env_rate)
    _check_as_of("AI_USD_TO_EUR_AS_OF", config.env_as_of, today)
    if config.env_as_of is not None and config.env_rate is None:
        raise FXConfigError("AI_USD_TO_EUR_AS_OF", "is set but AI_USD_TO_EUR is not.")
    _check_margin("AI_FX_MARGIN", config.env_margin)
    if (
        isinstance(config.max_age_days, bool)
        or not isinstance(config.max_age_days, int)
        or not MIN_MAX_AGE_DAYS <= config.max_age_days <= MAX_MAX_AGE_DAYS
    ):
        raise FXConfigError("AI_FX_MAX_AGE_DAYS", _MAX_AGE_PROBLEM)
    _check_rate("currency.base_usd_to_eur", config.catalog_rate)
    _check_as_of("currency.as_of", config.catalog_as_of, today)
    if config.catalog_as_of is not None and config.catalog_rate is None:
        raise FXConfigError("currency.as_of", "is set but currency.base_usd_to_eur is null.")
    _check_reference(config.catalog_reference)
    _check_margin("currency.conservative_margin", config.catalog_margin)


def _check_rate(field: str, value: Decimal | None) -> None:
    if value is None:
        return
    _require_decimal(field, value)
    # `is_finite` first: comparing a NaN raises Decimal.InvalidOperation.
    if not value.is_finite() or not MIN_RATE <= value <= MAX_RATE:
        raise FXConfigError(field, _RATE_PROBLEM)


def _check_margin(field: str, value: Decimal | None) -> None:
    if value is None:
        return
    _require_decimal(field, value)
    if not value.is_finite() or not MIN_MARGIN <= value <= MAX_MARGIN:
        raise FXConfigError(field, _MARGIN_PROBLEM)


def _check_as_of(field: str, value: date | None, today: date) -> None:
    if value is None:
        return
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{field} must be a calendar date (datetime.date).")
    if value > today:
        raise FXConfigError(field, _FUTURE_PROBLEM)


def _check_reference(value: str) -> None:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_REFERENCE_LENGTH:
        raise FXConfigError("currency.reference", _REFERENCE_PROBLEM)


def _require_decimal(field: str, value: object) -> None:
    """A float would quietly lose precision in the money path; only Decimal is accepted."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{field} must be a Decimal, not {type(value).__name__}.")
