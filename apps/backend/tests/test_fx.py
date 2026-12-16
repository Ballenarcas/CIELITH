"""Unit tests for the pure USD->EUR resolver: inputs in, one rate out, no clock or I/O."""

import ast
import inspect
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.fx import (
    ENV_REFERENCE,
    PARITY_REFERENCE,
    FXConfig,
    FXConfigError,
    FXRate,
    resolve_fx_rate,
)

TODAY = date(2026, 11, 12)
MAX_AGE_DAYS = 30
SHIPPED_REFERENCE = "parity fallback: no verified reference rate configured"
SHIPPED_MARGIN = Decimal("0.05")


def config(**overrides: Any) -> FXConfig:
    """The shipped catalog block; the environment is unset unless an override says otherwise."""
    values: dict[str, Any] = {
        "env_rate": None,
        "env_as_of": None,
        "env_margin": None,
        "max_age_days": MAX_AGE_DAYS,
        "catalog_rate": Decimal("1.0"),
        "catalog_as_of": None,
        "catalog_reference": SHIPPED_REFERENCE,
        "catalog_margin": SHIPPED_MARGIN,
    }
    values.update(overrides)
    return FXConfig(**values)


def resolved(**overrides: Any) -> FXRate:
    return resolve_fx_rate(config(**overrides), today=TODAY)


# The worked examples of the contract (§4.10), with today = 2026-11-12 and max age 30 days.
E_CASES: dict[str, FXConfig] = {
    "E1": config(),
    "E2": config(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1)),
    "E3": config(env_rate=Decimal("0.92")),
    "E4": config(env_rate=Decimal("0.92"), env_as_of=date(2026, 10, 1)),
    "E5": config(env_rate=Decimal("0.92"), env_as_of=date(2026, 10, 13)),
    "E6": config(catalog_rate=None),
    "E7": config(
        catalog_rate=Decimal("0.90"),
        catalog_as_of=date(2026, 11, 10),
        env_margin=Decimal("0.02"),
    ),
    "E8": config(env_rate=Decimal("1.10")),
    "E9": config(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1), env_margin=Decimal("0")),
    "E10": config(
        env_rate=Decimal("0.92"),
        env_as_of=date(2026, 11, 1),
        catalog_rate=Decimal("0.50"),
        catalog_as_of=date(2020, 1, 1),
    ),
}


def test_environment_rate_wins_over_catalog() -> None:
    rate = resolved(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1))

    assert rate.source == "environment"
    assert rate.reference == ENV_REFERENCE
    assert rate.base_rate == Decimal("0.92") and rate.as_of == date(2026, 11, 1)
    assert rate.age_days == 11 and rate.max_age_days == MAX_AGE_DAYS
    assert rate.stale is False and rate.estimated is False and rate.floor_applied is False
    assert rate.effective_rate == Decimal("0.966")


def test_catalog_rate_used_without_environment() -> None:
    rate = resolved(
        catalog_rate=Decimal("0.90"),
        catalog_as_of=date(2026, 11, 10),
        env_margin=Decimal("0.02"),
    )

    assert rate.source == "catalog"
    assert rate.reference == SHIPPED_REFERENCE
    assert rate.base_rate == Decimal("0.90") and rate.as_of == date(2026, 11, 10)
    assert rate.age_days == 2 and rate.stale is False and rate.estimated is False
    assert rate.margin == Decimal("0.02")
    assert rate.effective_rate == Decimal("0.918")


def test_parity_fallback_when_no_rate_configured() -> None:
    rate = resolved(catalog_rate=None, catalog_as_of=None)

    assert rate.source == "parity_fallback"
    assert rate.reference == PARITY_REFERENCE
    assert rate.base_rate == Decimal("1") and rate.as_of is None and rate.age_days is None
    assert rate.estimated is True and rate.stale is False and rate.floor_applied is False
    assert rate.effective_rate == Decimal("1.05")


def test_unselected_stale_catalog_date_does_not_taint_fresh_env_rate() -> None:
    rate = resolve_fx_rate(E_CASES["E10"], today=TODAY)

    assert rate.source == "environment"
    assert rate.as_of == date(2026, 11, 1) and rate.age_days == 11
    assert rate.stale is False and rate.estimated is False and rate.floor_applied is False
    assert rate.effective_rate == Decimal("0.966")


def test_unselected_fresh_catalog_date_does_not_rescue_undated_env_rate() -> None:
    rate = resolved(
        env_rate=Decimal("0.92"),
        env_as_of=None,
        catalog_rate=Decimal("0.90"),
        catalog_as_of=date(2026, 11, 11),
    )

    assert rate.as_of is None and rate.age_days is None
    assert rate.estimated is True and rate.stale is False
    assert rate.floor_applied is True and rate.effective_rate == Decimal("1.05")


def test_unselected_fresh_catalog_date_does_not_rescue_stale_env_rate() -> None:
    rate = resolved(
        env_rate=Decimal("0.92"),
        env_as_of=date(2026, 10, 1),
        catalog_rate=Decimal("0.90"),
        catalog_as_of=date(2026, 11, 11),
    )

    assert rate.age_days == 42 and rate.stale is True and rate.estimated is True
    assert rate.floor_applied is True and rate.effective_rate == Decimal("1.05")


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"catalog_as_of": date(2026, 11, 13)}, "cannot be in the future."),
        (
            {"catalog_rate": None, "catalog_as_of": date(2026, 11, 10)},
            "is set but currency.base_usd_to_eur is null.",
        ),
    ],
    ids=["future-date", "date-without-rate"],
)
def test_unselected_invalid_date_is_still_a_configuration_error(
    overrides: dict[str, Any], problem: str
) -> None:
    # The environment rate is selected, but invalid catalog configuration is never ignored.
    bad = config(env_rate=Decimal("0.92"), env_as_of=TODAY, **overrides)

    with pytest.raises(FXConfigError) as exc:
        resolve_fx_rate(bad, today=TODAY)
    assert exc.value.field == "currency.as_of"
    assert str(exc.value) == f"currency.as_of {problem}"


def test_undated_rate_is_estimated_and_floored() -> None:
    below_parity = resolve_fx_rate(E_CASES["E3"], today=TODAY)
    assert below_parity.estimated is True and below_parity.stale is False
    assert below_parity.floor_applied is True
    assert below_parity.base_rate == Decimal("0.92")
    assert below_parity.effective_rate == Decimal("1.05")

    above_parity = resolve_fx_rate(E_CASES["E8"], today=TODAY)
    assert above_parity.estimated is True and above_parity.floor_applied is False
    assert above_parity.base_rate == Decimal("1.10")
    assert above_parity.effective_rate == Decimal("1.155")


def test_stale_rate_is_estimated_and_floored() -> None:
    stale = resolve_fx_rate(E_CASES["E4"], today=TODAY)
    assert stale.age_days == 42 and stale.max_age_days == 30
    assert stale.stale is True and stale.estimated is True and stale.floor_applied is True
    assert stale.effective_rate == Decimal("1.05")

    # Exactly `max_age_days` old is not stale.
    boundary = resolve_fx_rate(E_CASES["E5"], today=TODAY)
    assert boundary.age_days == 30
    assert boundary.stale is False and boundary.estimated is False
    assert boundary.floor_applied is False and boundary.effective_rate == Decimal("0.966")


def test_margin_from_environment_overrides_catalog() -> None:
    override = resolve_fx_rate(E_CASES["E7"], today=TODAY)
    assert override.margin == Decimal("0.02") and override.effective_rate == Decimal("0.918")

    # Zero is a real value, not "unset".
    zero = resolve_fx_rate(E_CASES["E9"], today=TODAY)
    assert zero.margin == Decimal("0") and zero.effective_rate == Decimal("0.92")


def test_margin_applied_once() -> None:
    for name, case in E_CASES.items():
        rate = resolve_fx_rate(case, today=TODAY)
        safe_base = max(rate.base_rate, Decimal("1")) if rate.estimated else rate.base_rate
        assert rate.effective_rate == safe_base * (1 + rate.margin), name


def test_shipped_catalog_block() -> None:
    rate = resolve_fx_rate(E_CASES["E1"], today=TODAY)

    assert rate.source == "catalog"
    assert rate.reference == SHIPPED_REFERENCE
    assert rate.base_rate == Decimal("1") and rate.as_of is None
    assert rate.estimated is True and rate.stale is False and rate.floor_applied is False
    assert rate.margin == Decimal("0.05")
    assert rate.effective_rate == Decimal("1.05")


@pytest.mark.parametrize(
    ("overrides", "field", "problem"),
    [
        ({"env_rate": Decimal("0")}, "AI_USD_TO_EUR", "must be between 0.5 and 2.0 EUR per USD."),
        (
            {"env_rate": Decimal("NaN")},
            "AI_USD_TO_EUR",
            "must be between 0.5 and 2.0 EUR per USD.",
        ),
        (
            {"env_rate": Decimal("0.92"), "env_as_of": date(2026, 11, 13)},
            "AI_USD_TO_EUR_AS_OF",
            "cannot be in the future.",
        ),
        (
            {"env_rate": None, "env_as_of": date(2026, 11, 1)},
            "AI_USD_TO_EUR_AS_OF",
            "is set but AI_USD_TO_EUR is not.",
        ),
        ({"env_margin": Decimal("0.6")}, "AI_FX_MARGIN", "must be between 0 and 0.5."),
        ({"env_margin": Decimal("-0.01")}, "AI_FX_MARGIN", "must be between 0 and 0.5."),
        (
            {"env_margin": Decimal("NaN")},
            "AI_FX_MARGIN",
            "must be between 0 and 0.5.",
        ),
        ({"max_age_days": 0}, "AI_FX_MAX_AGE_DAYS", "must be between 1 and 365."),
        ({"max_age_days": 366}, "AI_FX_MAX_AGE_DAYS", "must be between 1 and 365."),
        ({"max_age_days": True}, "AI_FX_MAX_AGE_DAYS", "must be between 1 and 365."),
        (
            {"catalog_rate": Decimal("2.5")},
            "currency.base_usd_to_eur",
            "must be between 0.5 and 2.0 EUR per USD.",
        ),
        (
            {"catalog_rate": Decimal("NaN")},
            "currency.base_usd_to_eur",
            "must be between 0.5 and 2.0 EUR per USD.",
        ),
        (
            {"catalog_as_of": date(2026, 11, 13)},
            "currency.as_of",
            "cannot be in the future.",
        ),
        (
            {"catalog_rate": None, "catalog_as_of": date(2026, 11, 10)},
            "currency.as_of",
            "is set but currency.base_usd_to_eur is null.",
        ),
        (
            {"catalog_reference": ""},
            "currency.reference",
            "must be a non-empty text of at most 200 characters.",
        ),
        (
            {"catalog_reference": "   "},
            "currency.reference",
            "must be a non-empty text of at most 200 characters.",
        ),
        (
            {"catalog_reference": "x" * 201},
            "currency.reference",
            "must be a non-empty text of at most 200 characters.",
        ),
        (
            {"catalog_margin": Decimal("-0.01")},
            "currency.conservative_margin",
            "must be between 0 and 0.5.",
        ),
        # A valid environment margin never hides an invalid catalog one.
        (
            {"env_margin": Decimal("0.02"), "catalog_margin": Decimal("0.6")},
            "currency.conservative_margin",
            "must be between 0 and 0.5.",
        ),
    ],
)
def test_invalid_configuration_is_rejected(
    overrides: dict[str, Any], field: str, problem: str
) -> None:
    with pytest.raises(FXConfigError) as exc:
        resolve_fx_rate(config(**overrides), today=TODAY)

    assert exc.value.field == field
    assert str(exc.value) == f"{field} {problem}"


@pytest.mark.parametrize("rate", [Decimal("0.5"), Decimal("2.0")])
@pytest.mark.parametrize("field", ["AI_USD_TO_EUR", "currency.base_usd_to_eur"])
def test_manual_rate_sanity_range_accepts_the_bounds(field: str, rate: Decimal) -> None:
    if field == "AI_USD_TO_EUR":
        rate_info = resolved(env_rate=rate, env_as_of=TODAY, env_margin=Decimal("0"))
    else:
        rate_info = resolved(catalog_rate=rate, catalog_as_of=TODAY, catalog_margin=Decimal("0"))

    assert rate_info.base_rate == rate
    assert rate_info.effective_rate == rate  # accepted as given, never clamped


@pytest.mark.parametrize(
    "rate",
    [
        Decimal("0.092"),
        Decimal("0.49"),
        Decimal("2.01"),
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
@pytest.mark.parametrize("field", ["AI_USD_TO_EUR", "currency.base_usd_to_eur"])
def test_manual_rate_sanity_range_rejects_out_of_range_values(field: str, rate: Decimal) -> None:
    overrides = {"env_rate": rate} if field == "AI_USD_TO_EUR" else {"catalog_rate": rate}

    with pytest.raises(FXConfigError) as exc:
        resolve_fx_rate(config(**overrides), today=TODAY)
    assert exc.value.field == field
    assert "must be between 0.5 and 2.0 EUR per USD." in str(exc.value)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"env_rate": Decimal("9"), "env_margin": Decimal("9")},
            "AI_USD_TO_EUR must be between 0.5 and 2.0 EUR per USD.",
        ),
        (
            {"env_margin": Decimal("9"), "catalog_rate": Decimal("9")},
            "AI_FX_MARGIN must be between 0 and 0.5.",
        ),
        (
            {"max_age_days": 0, "catalog_reference": ""},
            "AI_FX_MAX_AGE_DAYS must be between 1 and 365.",
        ),
    ],
    ids=["rate-before-margin", "margin-before-catalog-rate", "max-age-before-reference"],
)
def test_first_invalid_field_is_reported(overrides: dict[str, Any], message: str) -> None:
    # Two invalid fields at once: the one earlier in the contract's §4.4 order is reported.
    with pytest.raises(FXConfigError) as exc:
        resolve_fx_rate(config(**overrides), today=TODAY)

    assert str(exc.value) == message


def test_today_must_be_a_date() -> None:
    parameter = inspect.signature(resolve_fx_rate).parameters["today"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty  # no implicit clock read

    with pytest.raises(TypeError, match="calendar date"):
        resolve_fx_rate(config(), today=datetime(2026, 11, 12, 0, 30))


def test_results_are_decimal() -> None:
    rate = resolved(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1))

    assert isinstance(rate.base_rate, Decimal)
    assert isinstance(rate.margin, Decimal)
    assert isinstance(rate.effective_rate, Decimal)
    assert rate.effective_rate == Decimal("0.966")

    # A float would silently lose precision; it is refused, not converted.
    with pytest.raises(TypeError, match="must be a Decimal"):
        resolve_fx_rate(config(env_rate=0.92), today=TODAY)


# --- FX-6 ----------------------------------------------------------------

FX_ALLOWED_IMPORTS = {"__future__", "dataclasses", "datetime", "decimal", "typing"}


def test_fx6_resolver_imports_only_the_standard_library() -> None:
    """FX-6: the resolver cannot reach the network or a third-party library by import.

    What this proves: every static `import`/`from` in app/ai/fx.py (module level or nested)
    names one of a few standard-library modules, and the module does not call `__import__`
    or use `importlib`. What it does not prove: that callers (pricing, deps, main) make no
    network calls, that no scheduler exists elsewhere, or that pyproject.toml gained no
    dependency. Those stay review checks.
    """
    import app.ai.fx as fx_module

    tree = ast.parse(Path(fx_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in fx.py"
            imported.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Name):
            assert node.id not in {"__import__", "importlib"}, node.id
    assert imported and imported <= FX_ALLOWED_IMPORTS, imported - FX_ALLOWED_IMPORTS
