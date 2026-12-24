"""Catalog format, resolved-rate attachment, and cost/snapshot behaviour."""

import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app import main
from app.ai.fx import FXConfig, FXConfigError, FXRate, resolve_fx_rate
from app.ai.pricing import CurrencyBlock, estimate_tokens, load_catalog
from app.ai.providers.base import Usage
from app.api.deps import get_catalog
from app.core.config import Settings, get_settings
from app.core.time import utcnow
from app.main import create_app

SHIPPED_REFERENCE = "parity fallback: no verified reference rate configured"
SHIPPED_CURRENCY: dict[str, Any] = {
    "base_usd_to_eur": 1.0,
    "as_of": None,
    "reference": SHIPPED_REFERENCE,
    "conservative_margin": 0.05,
}
# Required catalog metadata; it does not affect any cost below.
UNVERIFIED: dict[str, Any] = {
    "auto_routable": False,
    "verification": {
        "metadata": "unverified",
        "live_access": "unverified",
        "last_checked_on": None,
        "source": None,
    },
}
MODELS: list[dict[str, Any]] = [
    {"id": "test-model", "label": "Test model", "input_per_mtok": 1, "output_per_mtok": 5},
    {"id": "wide-model", "label": "Wide model", "input_per_mtok": 4, "output_per_mtok": 20},
    {"id": "cheap-model", "label": "Cheap model", "input_per_mtok": 0.10, "output_per_mtok": 0.50},
    {"id": "half-model", "label": "Half model", "input_per_mtok": 0.5, "output_per_mtok": 0},
]
MODELS = [{**model, **UNVERIFIED} for model in MODELS]
LEGACY_MESSAGE = (
    "The pricing catalog uses the removed top-level 'usd_to_eur'. "
    "Replace it with a 'currency' block."
)
UNRESOLVED_MESSAGE = "Catalog FX rate not resolved; call Catalog.with_fx() first."
TODAY = date(2026, 11, 12)


def catalog_document(
    *, currency: dict[str, Any] | None = None, models: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "version": "2026-01-01",
        "currency": SHIPPED_CURRENCY if currency is None else currency,
        "providers": {
            "test": {
                "label": "Test",
                "auto_routing": False,
                "models": MODELS if models is None else models,
            }
        },
    }


def write(tmp_path: Path, document: dict[str, Any], name: str = "pricing.json") -> str:
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def shipped_rate(**overrides: Any) -> FXRate:
    values: dict[str, Any] = {
        "env_rate": None,
        "env_as_of": None,
        "env_margin": None,
        "max_age_days": 30,
        "catalog_rate": Decimal("1"),
        "catalog_as_of": None,
        "catalog_reference": SHIPPED_REFERENCE,
        "catalog_margin": Decimal("0.05"),
    }
    values.update(overrides)
    return resolve_fx_rate(FXConfig(**values), today=TODAY)


@pytest.fixture(autouse=True)
def _clear_catalog_cache() -> Iterator[None]:
    load_catalog.cache_clear()
    yield
    load_catalog.cache_clear()


# --- format --------------------------------------------------------------------------


def test_currency_block_parses() -> None:
    block = CurrencyBlock.model_validate(SHIPPED_CURRENCY)

    assert block.base_usd_to_eur == Decimal("1") and block.as_of is None
    assert block.reference == SHIPPED_REFERENCE
    assert block.conservative_margin == Decimal("0.05")

    # Both keys are required, even when their value is null.
    nullable = CurrencyBlock.model_validate({**SHIPPED_CURRENCY, "base_usd_to_eur": None})
    assert nullable.base_usd_to_eur is None
    with pytest.raises(ValidationError):
        CurrencyBlock.model_validate({"reference": "x", "conservative_margin": 0.05})

    with pytest.raises(ValidationError):
        CurrencyBlock.model_validate({**SHIPPED_CURRENCY, "unknown": 1})
    with pytest.raises(ValidationError):
        CurrencyBlock.model_validate_json(
            json.dumps({**SHIPPED_CURRENCY, "base_usd_to_eur": float("nan")})
        )


def test_legacy_usd_to_eur_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path, {**catalog_document(), "usd_to_eur": 1.0})

    with pytest.raises(ValueError) as exc:
        load_catalog(path)
    assert str(exc.value) == LEGACY_MESSAGE


def test_missing_currency_is_rejected(tmp_path: Path) -> None:
    document = catalog_document()
    del document["currency"]

    with pytest.raises(ValidationError) as exc:
        load_catalog(write(tmp_path, document))
    assert "currency" in str(exc.value)


# --- resolved rate -------------------------------------------------------------------


def test_unresolved_catalog_cannot_cost(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document()))
    price = catalog.find("test", "test-model")
    assert price is not None

    for action in (
        lambda: catalog.usd_to_eur,
        lambda: catalog.cost(price, Usage(1, 1)),
        lambda: catalog.snapshot(price),
    ):
        with pytest.raises(RuntimeError, match=re.escape(UNRESOLVED_MESSAGE)):
            action()


def test_with_fx_returns_a_copy(tmp_path: Path) -> None:
    path = write(tmp_path, catalog_document())
    cached = load_catalog(path)
    first = cached.with_fx(shipped_rate())
    second = cached.with_fx(shipped_rate(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1)))

    assert load_catalog(path) is cached  # the shared instance is not mutated
    with pytest.raises(RuntimeError):
        _ = cached.usd_to_eur
    assert first is not cached and second is not cached and first is not second
    assert first.usd_to_eur == Decimal("1.05")
    assert second.usd_to_eur == Decimal("0.966")


def test_cost_uses_effective_rate_and_rounds_half_up(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document())).with_fx(shipped_rate())

    for model, usage, expected in (
        ("test-model", Usage(1000, 200), Decimal("0.002100")),
        ("wide-model", Usage(1000, 500), Decimal("0.014700")),
        ("test-model", Usage(2000, 1000), Decimal("0.007350")),
        ("cheap-model", Usage(1_000_000, 2_000_000), Decimal("1.155000")),
        ("cheap-model", Usage(1, 1), Decimal("0.000001")),
    ):
        price = catalog.find("test", model)
        assert price is not None
        assert catalog.cost(price, usage) == expected, model

    # 0.0000005 rounds up: half-up, not banker's rounding.
    exact = load_catalog(write(tmp_path, catalog_document(), "half.json")).with_fx(
        shipped_rate(env_rate=Decimal("1"), env_as_of=TODAY, env_margin=Decimal("0"))
    )
    half = exact.find("test", "half-model")
    assert half is not None
    assert exact.cost(half, Usage(1, 0)) == Decimal("0.000001")


def test_cost_input_and_output_components(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document())).with_fx(shipped_rate())
    price = catalog.find("test", "test-model")
    assert price is not None

    input_only = catalog.cost(price, Usage(1_000_000, 0))
    output_only = catalog.cost(price, Usage(0, 1_000_000))
    assert input_only == Decimal("1.050000")  # $1/M at 1.05
    assert output_only == Decimal("5.250000")  # $5/M at 1.05
    assert catalog.cost(price, Usage(1_000_000, 1_000_000)) == input_only + output_only


def test_snapshot_keys_and_values(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document())).with_fx(shipped_rate())
    price = catalog.find("test", "test-model")
    assert price is not None

    snapshot = catalog.snapshot(price)
    assert snapshot == {
        "version": "2026-01-01",
        "input_per_mtok_usd": "1",
        "output_per_mtok_usd": "5",
        "cache_read_per_mtok_usd": None,
        "cache_write_per_mtok_usd": None,
        "usd_to_eur": "1.05",
        "fx_source": "catalog",
        "fx_reference": SHIPPED_REFERENCE,
        "fx_as_of": None,
        "fx_estimated": True,
        "fx_stale": False,
        "fx_base_usd_to_eur": "1",
        "fx_floor_applied": False,
        "fx_margin": "0.05",
    }
    assert snapshot["fx_estimated"] is True
    assert snapshot["fx_stale"] is False and snapshot["fx_floor_applied"] is False
    assert snapshot["fx_as_of"] is None

    # A dated, fresh rate records its date and is not flagged as an estimate.
    dated = catalog.with_fx(
        shipped_rate(env_rate=Decimal("0.92"), env_as_of=date(2026, 11, 1), env_margin=Decimal("0"))
    )
    dated_snapshot = dated.snapshot(price)
    assert dated_snapshot["fx_source"] == "environment"
    assert dated_snapshot["fx_as_of"] == "2026-11-01"
    assert dated_snapshot["fx_estimated"] is False and dated_snapshot["fx_stale"] is False
    assert dated_snapshot["usd_to_eur"] == "0.92"


def test_snapshot_reproduces_cost(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document())).with_fx(shipped_rate())
    price = catalog.find("test", "wide-model")
    assert price is not None
    usage = Usage(1234, 567)
    snapshot = catalog.snapshot(price)

    recomputed = (
        (
            Decimal(usage.input_tokens) * Decimal(snapshot["input_per_mtok_usd"])
            + Decimal(usage.output_tokens) * Decimal(snapshot["output_per_mtok_usd"])
        )
        / Decimal(1_000_000)
        * Decimal(snapshot["usd_to_eur"])
    ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    assert recomputed == catalog.cost(price, usage)


# --- shipped catalog and wiring ------------------------------------------------------


def test_shipped_catalog_loads_with_parity_block() -> None:
    catalog = load_catalog()
    assert catalog.currency.base_usd_to_eur == Decimal("1")
    assert catalog.currency.as_of is None and catalog.currency.reference == SHIPPED_REFERENCE
    assert catalog.currency.conservative_margin == Decimal("0.05")

    resolved = get_catalog(get_settings())
    assert resolved.fx.source == "catalog"
    assert resolved.fx.estimated is True and resolved.fx.stale is False
    assert resolved.usd_to_eur == Decimal("1.05")

    haiku = resolved.find("anthropic", "claude-haiku-5-5")
    assert haiku is not None
    # 1 000 000 input at $0.10 + 2 000 000 output at $0.50 = $1.10, at 1.05.
    assert resolved.cost(haiku, Usage(1_000_000, 2_000_000)) == Decimal("1.155000")
    assert resolved.cost(haiku, Usage(0, 0)) == Decimal("0.000000")
    assert resolved.cost(haiku, Usage(1, 1)) == Decimal("0.000001")  # rounded, not dropped
    assert resolved.find("anthropic", "gpt-6-luna") is None
    assert resolved.find("nobody", "x") is None
    assert estimate_tokens("") == 0 and estimate_tokens("abcd") == 2


def test_pricing_file_can_be_replaced(tmp_path: Path) -> None:
    # Dated yesterday so the rate is always fresh, whatever day the suite runs.
    as_of = (utcnow().date() - timedelta(days=1)).isoformat()
    path = write(
        tmp_path,
        catalog_document(
            currency={
                "base_usd_to_eur": 0.5,
                "as_of": as_of,
                "reference": "custom test reference",
                "conservative_margin": 0,
            }
        ),
    )

    catalog = get_catalog(Settings(ai_pricing_file=path, _env_file=None))
    assert catalog.version == "2026-01-01"
    assert catalog.fx.source == "catalog" and catalog.fx.estimated is False
    assert catalog.fx.as_of is not None and catalog.fx.as_of.isoformat() == as_of
    assert catalog.usd_to_eur == Decimal("0.5")

    price = catalog.find("test", "wide-model")
    assert price is not None
    # ($4 + $20) for a million of each, converted at 0.5.
    assert catalog.cost(price, Usage(1_000_000, 1_000_000)) == Decimal("12.000000")


def test_get_catalog_uses_environment_settings() -> None:
    as_of = utcnow().date() - timedelta(days=1)
    catalog = get_catalog(
        Settings(
            ai_usd_to_eur=Decimal("0.92"),
            ai_usd_to_eur_as_of=as_of,
            ai_fx_margin=Decimal("0.01"),
            ai_fx_max_age_days=90,
            _env_file=None,
        )
    )

    assert catalog.fx.source == "environment"
    assert catalog.fx.as_of == as_of and catalog.fx.age_days == 1
    assert catalog.fx.estimated is False and catalog.fx.stale is False
    assert catalog.fx.margin == Decimal("0.01")  # the environment margin wins
    assert catalog.usd_to_eur == Decimal("0.9292")

    invalid = Settings(ai_usd_to_eur=Decimal("0.092"), _env_file=None)
    with pytest.raises(FXConfigError) as exc:
        get_catalog(invalid)
    assert exc.value.field == "AI_USD_TO_EUR"


# --- startup check -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "value", "field"),
    [
        ("AI_FX_MARGIN", "0.9", "AI_FX_MARGIN"),
        ("AI_USD_TO_EUR", "0.092", "AI_USD_TO_EUR"),
        ("AI_USD_TO_EUR_AS_OF", "2026-11-01", "AI_USD_TO_EUR_AS_OF"),
        ("AI_FX_MAX_AGE_DAYS", "0", "AI_FX_MAX_AGE_DAYS"),
    ],
)
def test_startup_rejects_invalid_fx_configuration(
    monkeypatch: pytest.MonkeyPatch, key: str, value: str, field: str
) -> None:
    monkeypatch.setenv(key, value)
    get_settings.cache_clear()

    with pytest.raises(RuntimeError) as exc:
        create_app()
    assert isinstance(exc.value.__cause__, FXConfigError)
    assert exc.value.__cause__.field == field
    assert str(exc.value).startswith(f"Invalid AI pricing or exchange-rate configuration: {field}")
    assert "AI_PRICING_FILE" in str(exc.value)  # tells the operator where to look


def test_startup_rejects_an_invalid_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def start_with(path: Path) -> RuntimeError:
        monkeypatch.setenv("AI_PRICING_FILE", str(path))
        get_settings.cache_clear()
        load_catalog.cache_clear()
        with pytest.raises(RuntimeError) as exc:
            create_app()
        return exc.value

    legacy = start_with(Path(write(tmp_path, {**catalog_document(), "usd_to_eur": 1.0})))
    assert isinstance(legacy.__cause__, ValueError) and LEGACY_MESSAGE in str(legacy)

    document = catalog_document()
    del document["currency"]
    missing = start_with(Path(write(tmp_path, document, "missing.json")))
    assert isinstance(missing.__cause__, ValidationError) and "currency" in str(missing)

    unreadable = start_with(tmp_path / "does-not-exist.json")
    assert isinstance(unreadable.__cause__, OSError)


def test_startup_reports_a_type_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def float_rate(settings: Settings) -> None:
        raise TypeError("AI_USD_TO_EUR must be a Decimal, not float.")

    monkeypatch.setattr(main, "get_catalog", float_rate)
    with pytest.raises(RuntimeError, match="must be a Decimal") as exc:
        create_app()
    assert isinstance(exc.value.__cause__, TypeError)


def test_startup_accepts_a_stale_rate_as_an_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_USD_TO_EUR", "0.92")
    monkeypatch.setenv("AI_USD_TO_EUR_AS_OF", "2020-01-01")
    get_settings.cache_clear()

    create_app()  # does not raise
    rate = get_catalog(get_settings()).fx
    assert rate.stale is True and rate.estimated is True and rate.effective_rate == Decimal("1.05")


def test_malformed_fx_setting_stops_startup_naming_the_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_USD_TO_EUR", "ninety-two cents")
    get_settings.cache_clear()

    with pytest.raises(ValidationError, match="ai_usd_to_eur"):
        create_app()


# --- prompt caching prices -----------------------------------------------------------


def cached_models() -> list[dict[str, Any]]:
    return [
        {
            "id": "cached-model",
            "label": "Cached",
            "input_per_mtok": 2,
            "output_per_mtok": 10,
            "cache_read_per_mtok": 0.10,
            "cache_write_per_mtok": 2.50,
            **UNVERIFIED,
        },
        {
            "id": "plain-model",
            "label": "Plain",
            "input_per_mtok": 2,
            "output_per_mtok": 10,
            **UNVERIFIED,
        },
        {
            "id": "half-cache",
            "label": "Half cache",
            "input_per_mtok": 2,
            "output_per_mtok": 0,
            "cache_read_per_mtok": 0.5,
            "cache_write_per_mtok": 2.5,
            **UNVERIFIED,
        },
    ]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, (None, None)),
        ({"cache_read_per_mtok": None, "cache_write_per_mtok": None}, (None, None)),
        ({"cache_read_per_mtok": 0, "cache_write_per_mtok": 0}, (Decimal("0"), Decimal("0"))),
        (
            {"cache_read_per_mtok": 0.10, "cache_write_per_mtok": 2.50},
            (Decimal("0.10"), Decimal("2.50")),
        ),
    ],
)
def test_model_cache_prices_valid_forms(
    tmp_path: Path, overrides: dict[str, Any], expected: tuple[Decimal | None, Decimal | None]
) -> None:
    entry = {
        "id": "m",
        "label": "M",
        "input_per_mtok": 1,
        "output_per_mtok": 5,
        **UNVERIFIED,
        **overrides,
    }
    catalog = load_catalog(write(tmp_path, catalog_document(models=[entry])))
    price = catalog.find("test", "m")
    assert price is not None
    assert (price.cache_read_per_mtok, price.cache_write_per_mtok) == expected


@pytest.mark.parametrize(
    "overrides",
    [
        {"cache_read_per_mtok": 0.10},
        {"cache_read_per_mtok": 0.10, "cache_write_per_mtok": None},
        {"cache_write_per_mtok": 2.50},
        {"cache_read_per_mtok": None, "cache_write_per_mtok": 2.50},
        {"cache_read_per_mtok": -0.01, "cache_write_per_mtok": 2.50},
        {"cache_read_per_mtok": 0.10, "cache_write_per_mtok": -1},
    ],
)
def test_model_cache_prices_reject_partial_or_negative(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    entry = {
        "id": "m",
        "label": "M",
        "input_per_mtok": 1,
        "output_per_mtok": 5,
        **UNVERIFIED,
        **overrides,
    }
    with pytest.raises(ValidationError):
        load_catalog(write(tmp_path, catalog_document(models=[entry])))


def test_cost_applies_cache_rates_and_falls_back_when_unset(tmp_path: Path) -> None:
    path = write(tmp_path, catalog_document(models=cached_models()))
    catalog = load_catalog(path).with_fx(shipped_rate())
    cached = catalog.find("test", "cached-model")
    plain = catalog.find("test", "plain-model")
    assert cached is not None and plain is not None

    # 100k ordinary @ $2 + 600k read @ $0.10 + 300k write @ $2.50 + 500k out @ $10 = $6.01 * 1.05
    mixed = Usage(1_000_000, 500_000, cache_read_tokens=600_000, cache_write_tokens=300_000)
    assert catalog.cost(cached, mixed) == Decimal("6.310500")
    assert catalog.cost(cached, Usage(1_000_000, 0, cache_read_tokens=1_000_000)) == Decimal(
        "0.105000"
    )
    assert catalog.cost(cached, Usage(1_000_000, 0, cache_write_tokens=1_000_000)) == Decimal(
        "2.625000"
    )
    assert catalog.cost(cached, Usage(1_000_000, 500_000)) == Decimal("7.350000")

    # Without cache prices, cached tokens cost the ordinary input rate.
    assert catalog.cost(plain, mixed) == catalog.cost(plain, Usage(1_000_000, 500_000))

    # Half-up rounding applies to cached token costs too (0.0000005 -> 0.000001).
    exact = load_catalog(path).with_fx(
        shipped_rate(env_rate=Decimal("1"), env_as_of=TODAY, env_margin=Decimal("0"))
    )
    half = exact.find("test", "half-cache")
    assert half is not None
    assert exact.cost(half, Usage(1, 0, cache_read_tokens=1)) == Decimal("0.000001")


def test_snapshot_includes_cache_prices_and_reproduces_cached_cost(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, catalog_document(models=cached_models()))).with_fx(
        shipped_rate()
    )
    price = catalog.find("test", "cached-model")
    assert price is not None

    snapshot = catalog.snapshot(price)
    read_s, write_s = snapshot["cache_read_per_mtok_usd"], snapshot["cache_write_per_mtok_usd"]
    assert isinstance(read_s, str) and Decimal(read_s) == Decimal("0.10")
    assert isinstance(write_s, str) and Decimal(write_s) == Decimal("2.50")

    usage = Usage(1234, 567, cache_read_tokens=800, cache_write_tokens=200)
    ordinary = usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens
    recomputed = (
        (
            Decimal(ordinary) * Decimal(snapshot["input_per_mtok_usd"])
            + Decimal(usage.cache_read_tokens) * Decimal(read_s)
            + Decimal(usage.cache_write_tokens) * Decimal(write_s)
            + Decimal(usage.output_tokens) * Decimal(snapshot["output_per_mtok_usd"])
        )
        / Decimal(1_000_000)
        * Decimal(snapshot["usd_to_eur"])
    ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    assert recomputed == catalog.cost(price, usage)
