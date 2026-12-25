"""Catalog metadata and rules: verification, limits, efforts, V1-V9, V11, V14.

V1-V9 are the catalog integrity rules.
"""

import copy
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.pricing import DEFAULT_PRICING_FILE, Catalog, load_catalog
from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import (
    CatalogConfigError,
    check_ai_defaults,
    check_catalog_at_startup,
    default_model,
)
from app.core.config import Settings
from tests.ai_fakes import catalog_with_unverified_anthropic

LEGACY_MESSAGE = (
    "The pricing catalog uses the removed top-level 'usd_to_eur'. "
    "Replace it with a 'currency' block."
)
OPENAI_DOCS = "https://developers.openai.com/api/docs/models/"
ALL_EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"]


def verification(metadata: str = "verified", live: str = "unverified") -> dict[str, Any]:
    return {
        "metadata": metadata,
        "live_access": live,
        "last_checked_on": "2026-11-12" if metadata == "verified" else None,
        "source": f"{OPENAI_DOCS}x" if metadata == "verified" else None,
    }


def model(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "m",
        "label": "M",
        "input_per_mtok": 1,
        "output_per_mtok": 2,
        "context_window_tokens": 1000,
        "max_output_tokens": 100,
        "reasoning_efforts": ["low", "medium"],
        "default_reasoning_effort": "medium",
        "auto_routable": False,
        "verification": verification(),
    }
    entry.update(overrides)
    return entry


def document(*models: dict[str, Any], **provider: Any) -> dict[str, Any]:
    return {
        "version": "2026-01-01",
        "currency": {
            "base_usd_to_eur": 1.0,
            "as_of": None,
            "reference": "test",
            "conservative_margin": 0.05,
        },
        "providers": {
            "p": {"label": "P", "auto_routing": False, "models": list(models) or [model()]}
            | provider
        },
    }


# --- shipped catalog -----------------------------------------------------------------

ANTHROPIC_DOCS = "https://platform.claude.com/docs/en/models/{}/overview"
SHIPPED: dict[str, dict[str, Any]] = {
    # id: (input, output, efforts, default effort)
    "anthropic": {
        "claude-fable-5-2": ("8", "40", ALL_EFFORTS[1:], "high"),
        "claude-opus-5-6": ("4", "20", ALL_EFFORTS[1:], "medium"),
        "claude-opus-5-5": ("4", "20", ALL_EFFORTS[1:], "medium"),
        "claude-sonnet-5-6": ("2", "10", ALL_EFFORTS[1:], "medium"),
        "claude-sonnet-5-5": ("2", "10", ALL_EFFORTS[1:], "high"),
        "claude-haiku-5-5": ("0.1", "0.5", ALL_EFFORTS[1:], "medium"),
    },
    "openai": {
        "gpt-6.3-astra": ("8", "40", ALL_EFFORTS[1:], None),
        "gpt-6.2-sol": ("2", "10", ALL_EFFORTS[1:], None),
        "gpt-6.1-terra": ("1", "5", ALL_EFFORTS, "medium"),
        "gpt-6-luna": ("0.1", "0.5", ALL_EFFORTS, "medium"),
    },
}


@pytest.mark.parametrize(
    ("provider", "context", "threshold"),
    [("anthropic", 1_000_000, 100_000), ("openai", 1_050_000, 272_000)],
)
def test_shipped_models_are_documented_but_not_live_tested(
    provider: str, context: int, threshold: int
) -> None:
    catalog = load_catalog()
    shipped = catalog.providers[provider]
    assert shipped.auto_routing is False
    assert shipped.long_context_threshold_tokens == threshold
    assert [m.id for m in shipped.models] == list(SHIPPED[provider])

    for entry in shipped.models:
        price_in, price_out, efforts, default = SHIPPED[provider][entry.id]
        assert (entry.input_per_mtok, entry.output_per_mtok) == (
            Decimal(price_in),
            Decimal(price_out),
        )
        assert entry.context_window_tokens == context and entry.max_output_tokens == 128_000
        assert entry.reasoning_efforts == efforts
        assert entry.default_reasoning_effort == default
        assert entry.auto_routable is False
        assert entry.verification.metadata == "verified"
        assert entry.verification.live_access == "unverified"  # never implied by metadata
        earlier = entry.id in ("claude-opus-5-5", "claude-sonnet-5-5")
        assert entry.verification.last_checked_on == date(2026, 12, 16 if earlier else 25)
        assert entry.verification.source == (
            # The page of Sol does not list its levels; the list of models does.
            (OPENAI_DOCS + entry.id).removesuffix("/gpt-6.2-sol")
            if provider == "openai"
            else ANTHROPIC_DOCS.format(entry.id.removeprefix("claude-"))
        )
        assert catalog.is_verified(entry)

    assert [m.id for m in catalog.verified_models(provider)] == list(SHIPPED[provider])
    assert catalog.verified_models("nobody") == []


def test_shipped_catalog_keeps_version_and_currency_block() -> None:
    catalog = load_catalog()
    assert catalog.version == "2026-12-25"
    assert catalog.currency.base_usd_to_eur == Decimal("1")
    assert catalog.currency.as_of is None
    assert catalog.currency.reference == "parity fallback: no verified reference rate configured"
    assert catalog.currency.conservative_margin == Decimal("0.05")


def test_no_automatic_routing_anywhere_in_the_shipped_catalog() -> None:
    catalog = load_catalog()
    for entry in catalog.providers.values():
        assert entry.auto_routing is False
        assert all(m.auto_routable is False for m in entry.models)


SHIPPED_CACHE_PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-fable-5-2": (Decimal("0.20"), Decimal("10")),
    "claude-opus-5-6": (Decimal("0.20"), Decimal("5")),
    "claude-opus-5-5": (Decimal("0.20"), Decimal("5")),
    "claude-sonnet-5-6": (Decimal("0.10"), Decimal("2.50")),
    "claude-sonnet-5-5": (Decimal("0.10"), Decimal("2.50")),
    "claude-haiku-5-5": (Decimal("0.01"), Decimal("0.125")),
    "gpt-6.3-astra": (Decimal("0.40"), Decimal("10")),
    "gpt-6.2-sol": (Decimal("0.10"), Decimal("2.50")),
    "gpt-6.1-terra": (Decimal("0.05"), Decimal("1.25")),
    "gpt-6-luna": (Decimal("0.01"), Decimal("0.125")),
}


def test_shipped_models_have_documented_cache_prices() -> None:
    catalog = load_catalog()
    seen: dict[str, tuple[Decimal | None, Decimal | None]] = {
        model.id: (model.cache_read_per_mtok, model.cache_write_per_mtok)
        for entry in catalog.providers.values()
        for model in entry.models
    }
    assert set(seen) == set(SHIPPED_CACHE_PRICES)
    for model_id, expected in SHIPPED_CACHE_PRICES.items():
        assert seen[model_id] == expected, model_id


# --- rules ---------------------------------------------------------------------------


def test_v11_auto_routable_model_under_non_routing_provider_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"p/m has auto_routable: true .*\(V11\)"):
        Catalog.model_validate(document(model(auto_routable=True)))


def test_v11_does_not_block_a_routing_provider() -> None:
    # The rule is only "no routable model under a non-routing provider"; nothing ships this.
    catalog = Catalog.model_validate(document(model(auto_routable=True), auto_routing=True))
    assert catalog.providers["p"].models[0].auto_routable is True


def test_v14_unverified_model_may_have_unknown_capabilities() -> None:
    catalog = Catalog.model_validate(
        document(
            model(
                context_window_tokens=None,
                max_output_tokens=None,
                reasoning_efforts=None,
                default_reasoning_effort=None,
                verification=verification("unverified"),
            )
        )
    )
    entry = catalog.providers["p"].models[0]
    assert entry.context_window_tokens is None and entry.reasoning_efforts is None
    assert not catalog.is_verified(entry)


def test_capabilities_may_be_omitted_but_routing_and_verification_are_required() -> None:
    minimal = model()
    for key in (
        "context_window_tokens",
        "max_output_tokens",
        "reasoning_efforts",
        "default_reasoning_effort",
    ):
        del minimal[key]
    assert (
        Catalog.model_validate(document(minimal)).providers["p"].models[0].max_output_tokens is None
    )

    for key in ("auto_routable", "verification"):
        broken = model()
        del broken[key]
        with pytest.raises(ValidationError, match=key):
            Catalog.model_validate(document(broken))

    no_routing = document()
    del no_routing["providers"]["p"]["auto_routing"]
    with pytest.raises(ValidationError, match="auto_routing"):
        Catalog.model_validate(no_routing)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"verification": verification("approved")}, "metadata"),
        ({"verification": verification(live="tested")}, "live_access"),
        ({"verification": {**verification(), "extra": 1}}, "extra"),
        ({"verification": {**verification(), "last_checked_on": "yesterday"}}, "last_checked_on"),
        ({"verification": {**verification(), "source": ""}}, "source"),
        ({"context_window_tokens": 0}, "context_window_tokens"),
        ({"max_output_tokens": -1}, "max_output_tokens"),
        ({"reasoning_efforts": []}, "reasoning_efforts"),
        ({"reasoning_efforts": [""]}, "reasoning_efforts"),
        ({"default_reasoning_effort": "high"}, "default_reasoning_effort 'high'"),
        (
            {"reasoning_efforts": None, "default_reasoning_effort": "medium"},
            "default_reasoning_effort 'medium'",
        ),
    ],
)
def test_invalid_model_metadata_is_rejected(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        Catalog.model_validate(document(model(**overrides)))


def test_default_effort_may_be_unknown_when_efforts_are_listed() -> None:
    # gpt-6.3-astra: its documentation lists efforts but states no default.
    catalog = Catalog.model_validate(document(model(default_reasoning_effort=None)))
    assert catalog.providers["p"].models[0].default_reasoning_effort is None


def test_invalid_long_context_threshold_is_rejected() -> None:
    with pytest.raises(ValidationError, match="long_context_threshold_tokens"):
        Catalog.model_validate(document(long_context_threshold_tokens=0))


def test_legacy_rate_key_is_rejected_on_every_construction() -> None:
    legacy = {**document(), "usd_to_eur": 1.0}
    with pytest.raises(ValidationError, match=LEGACY_MESSAGE.replace(".", r"\.")):
        Catalog.model_validate(legacy)
    with pytest.raises(ValidationError, match="removed top-level 'usd_to_eur'"):
        Catalog.model_validate_json(__import__("json").dumps(legacy))


def test_validation_does_not_mutate_the_document() -> None:
    original = document()
    snapshot = copy.deepcopy(original)
    Catalog.model_validate(original)
    assert original == snapshot


# --- V1-V9 ---------------------------------------------------------------------------

TODAY = date(2026, 11, 13)


def test_shipped_catalog_passes_v1_to_v9() -> None:
    catalog = load_catalog()  # V1, V3, V4, V6, V7, V8, V9: model validation
    assert catalog.version == "2026-12-25"  # unchanged by V9
    check_catalog_at_startup(
        catalog, ProviderRegistry(defaults()).names(), date(2026, 12, 25)
    )  # V2, V5


def test_v1_duplicate_model_id_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"Provider p lists model id\(s\) m more .*\(V1\)"):
        Catalog.model_validate(document(model(), model(label="Again")))
    # The same id under two providers is two different models.
    two = document()
    two["providers"]["q"] = copy.deepcopy(two["providers"]["p"])
    Catalog.model_validate(two)


def test_v2_catalog_provider_without_adapter_stops_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = Catalog.model_validate(document())  # a made-up provider is a valid catalog
    with pytest.raises(CatalogConfigError, match=r"provider\(s\) p have no registered .*\(V2\)"):
        check_catalog_at_startup(catalog, ["anthropic", "openai"], TODAY)
    check_catalog_at_startup(catalog, ["p"], TODAY)

    from app.core.config import get_settings
    from app.main import create_app

    shipped = json.loads(DEFAULT_PRICING_FILE.read_text(encoding="utf-8"))
    shipped["providers"]["mistral"] = document()["providers"]["p"]
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(shipped), encoding="utf-8")
    monkeypatch.setenv("AI_PRICING_FILE", str(path))
    get_settings.cache_clear()
    load_catalog.cache_clear()
    with pytest.raises(RuntimeError, match=r"Invalid AI pricing catalog: .*mistral.*\(V2\)") as exc:
        create_app()
    assert isinstance(exc.value.__cause__, CatalogConfigError)


@pytest.mark.parametrize(
    "broken",
    [{"source": None}, {"last_checked_on": None}, {"source": None, "last_checked_on": None}],
)
def test_v3_verified_metadata_requires_date_and_source(broken: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match=r"needs last_checked_on and source \(V3\)"):
        Catalog.model_validate(document(model(verification={**verification(), **broken})))


def test_v4_live_access_requires_verified_metadata() -> None:
    unverified_live = {**verification("unverified"), "live_access": "verified"}
    with pytest.raises(ValidationError, match=r"requires metadata: verified \(V4\)"):
        Catalog.model_validate(document(model(verification=unverified_live)))
    Catalog.model_validate(document(model(verification=verification(live="verified"))))


def test_v5_future_check_date_stops_startup() -> None:
    future = {**verification(), "last_checked_on": "2026-11-14"}
    catalog = Catalog.model_validate(document(model(verification=future)))
    with pytest.raises(CatalogConfigError, match=r"p/m has last_checked_on 2026-11-14.*\(V5\)"):
        check_catalog_at_startup(catalog, ["p"], TODAY)
    check_catalog_at_startup(catalog, ["p"], date(2026, 11, 14))  # today is not the future


def test_v6_output_limit_exceeds_context_window() -> None:
    with pytest.raises(ValidationError, match=r"max_output_tokens 1001 exceeds .* 1000 \(V6\)"):
        Catalog.model_validate(document(model(max_output_tokens=1001)))
    Catalog.model_validate(document(model(max_output_tokens=1000)))
    Catalog.model_validate(document(model(context_window_tokens=None, max_output_tokens=5000)))


def test_v7_reasoning_efforts_have_no_duplicates() -> None:
    with pytest.raises(ValidationError, match=r"m: reasoning_efforts has duplicates \(V7\)"):
        Catalog.model_validate(document(model(reasoning_efforts=["low", "medium", "low"])))
    # Each model's own list is its vocabulary: no global list rejects a model's value.
    Catalog.model_validate(
        document(model(reasoning_efforts=["minimal"], default_reasoning_effort="minimal"))
    )


@pytest.mark.parametrize(
    "source", ["http://example.com/m", "developers.openai.com/m", "https://", "ftp://x/m"]
)
def test_v8_source_is_an_https_url(source: str) -> None:
    with pytest.raises(ValidationError, match=r"must be an https:// URL \(V8\)"):
        Catalog.model_validate(document(model(verification={**verification(), "source": source})))


@pytest.mark.parametrize("version", ["test-1", "v2", "12/11/2026", "20261112", "2026-13-01"])
def test_v9_catalog_version_is_an_iso_date(version: str) -> None:
    with pytest.raises(ValidationError, match=r"must be a YYYY-MM-DD date \(V9\)"):
        Catalog.model_validate({**document(), "version": version})


# --- defaults and startup (V12, V13) -------------------------------------------------


def defaults(**env: str) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_v12_default_model_is_the_configured_verified_one_or_none() -> None:
    catalog = load_catalog()
    assert default_model(defaults(), catalog, "openai") == "gpt-6-luna"
    assert (
        default_model(defaults(ai_openai_model="gpt-6.2-sol"), catalog, "openai") == "gpt-6.2-sol"
    )
    # Unknown: no fallback to the provider's first catalog model.
    assert default_model(defaults(ai_openai_model="gpt-retired"), catalog, "openai") is None
    assert default_model(defaults(), catalog, "anthropic") == "claude-opus-5-6"
    # Unverified: no default, and no substitute.
    assert default_model(defaults(), catalog_with_unverified_anthropic(), "anthropic") is None
    assert default_model(defaults(), catalog, "nobody") is None


def test_v13_shipped_defaults_pass_and_tolerate_an_unverified_anthropic_model() -> None:
    config = defaults()
    assert (config.ai_default_provider, config.ai_openai_model) == ("openai", "gpt-6-luna")
    assert config.ai_anthropic_model == "claude-opus-5-6"
    check_ai_defaults(config, load_catalog())  # does not raise, and needs no API key
    check_ai_defaults(config, catalog_with_unverified_anthropic())
    check_ai_defaults(defaults(ai_default_provider="anthropic"), load_catalog())


@pytest.mark.parametrize(
    ("env", "variable", "problem"),
    [
        (
            {"ai_openai_model": "gpt-retired"},
            "AI_OPENAI_MODEL",
            "is not a model of provider openai",
        ),
        (
            {"ai_openai_model": "claude-opus-5-5"},
            "AI_OPENAI_MODEL",
            "is not a model of provider openai",
        ),
    ],
)
def test_v13_invalid_defaults_are_configuration_errors(
    env: dict[str, str], variable: str, problem: str
) -> None:
    with pytest.raises(CatalogConfigError, match=problem) as exc:
        check_ai_defaults(defaults(**env), load_catalog())
    assert str(exc.value).startswith(variable)


def test_v13_default_provider_needs_a_verified_model() -> None:
    with pytest.raises(CatalogConfigError, match="no model with verified") as exc:
        check_ai_defaults(
            defaults(ai_default_provider="anthropic"), catalog_with_unverified_anthropic()
        )
    assert str(exc.value).startswith("AI_DEFAULT_PROVIDER")


def test_v12_unverified_default_model_is_a_configuration_error() -> None:
    unverified_default = document(
        model(id="gpt-6-luna", verification=verification("unverified")), model(id="other")
    )
    unverified_default["providers"] = {"openai": unverified_default["providers"]["p"]}
    catalog = Catalog.model_validate(unverified_default)
    with pytest.raises(CatalogConfigError, match="AI_OPENAI_MODEL=gpt-6-luna has unverified"):
        check_ai_defaults(defaults(), catalog)


def test_startup_enforces_the_default_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.core.config import get_settings
    from app.main import create_app

    unverified = tmp_path / "pricing.json"
    unverified.write_text(catalog_with_unverified_anthropic().model_dump_json(exclude={"fx"}))
    monkeypatch.setenv("AI_PRICING_FILE", str(unverified))
    monkeypatch.setenv("AI_DEFAULT_PROVIDER", "anthropic")
    get_settings.cache_clear()
    with pytest.raises(
        RuntimeError, match="Invalid AI default model configuration: AI_DEFAULT_PROVIDER=anthropic"
    ) as exc:
        create_app()
    assert isinstance(exc.value.__cause__, CatalogConfigError)

    monkeypatch.setenv("AI_DEFAULT_PROVIDER", "openai")
    monkeypatch.setenv("AI_OPENAI_MODEL", "gpt-retired")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="AI_OPENAI_MODEL=gpt-retired"):
        create_app()

    # Shipped defaults, an unverified Anthropic model and no API keys: the app starts.
    monkeypatch.delenv("AI_OPENAI_MODEL")
    monkeypatch.setenv("AI_ANTHROPIC_MODEL", "claude-opus-5-5")
    get_settings.cache_clear()
    create_app()
