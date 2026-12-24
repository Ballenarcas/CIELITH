"""verify-provider with fake providers: no network, no keys, no real model call."""

import asyncio
import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest

from app import cli
from app.ai import verify_provider as vp
from app.ai.fx import FXConfigError
from app.ai.pricing import Catalog
from app.ai.providers.base import ProviderError
from app.api.deps import get_catalog
from app.core.config import Settings
from tests.ai_fakes import (
    FakeProvider,
    FakeRegistry,
    catalog_with_unverified_anthropic,
    reply,
)

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
SECRET = "sk-test-SECRET-VALUE-0000"
LUNA, TERRA = "gpt-6-luna", "gpt-6.1-terra"


def shipped_catalog() -> Catalog:
    return get_catalog(Settings(_env_file=None))


def unverified_catalog() -> Catalog:
    providers = catalog_with_unverified_anthropic().providers
    return shipped_catalog().model_copy(update={"providers": providers})


def no_provider(name: str) -> Any:
    raise AssertionError(f"provider {name} must not be contacted")


class Confirm:
    """Records each prompt and the provider requests already made when it was asked."""

    def __init__(self, answer: bool, provider: FakeProvider | None = None) -> None:
        self.answer, self.provider = answer, provider
        self.prompts: list[str] = []
        self.requests_before: list[int] = []

    def __call__(self, prompt: str) -> bool:
        self.prompts.append(prompt)
        if self.provider is not None:
            self.requests_before.append(len(self.provider.requests))
        return self.answer


def run(
    options: vp.Options,
    *,
    provider: Any = None,
    confirm: Any = None,
    catalog: Any = shipped_catalog,
) -> tuple[dict[str, Any], int, list[str]]:
    lines: list[str] = []
    report, code = asyncio.run(
        vp.run(
            options,
            load_catalog=catalog,
            get_provider=(lambda name: provider) if provider is not None else no_provider,
            confirm=confirm or Confirm(True),
            now=lambda: NOW,
            request_timeout_seconds=30.0,
            out=lines.append,
        )
    )
    return report, code, lines


def money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def statuses(report: dict[str, Any]) -> list[str]:
    return [m["status"] for m in report["models"]]


# --- simulation ----------------------------------------------------------------------


def test_simulation_contacts_no_provider_and_shows_only_the_output_estimate() -> None:
    report, code, lines = run(vp.Options("openai", [LUNA, TERRA]))  # get_provider would fail
    assert code == 0
    assert statuses(report) == ["simulated", "simulated"]
    luna = report["models"][0]
    assert luna["input_tokens"] is None and luna["input_tokens_note"] == vp.NOT_COUNTED
    assert luna["estimated_input_eur"] is None and luna["estimated_total_eur"] is None
    # gpt-6-luna: 64 output tokens at $0.50/M x 1.05 (the shipped, estimated rate).
    assert luna["max_output_tokens"] == 64
    assert luna["estimated_output_eur"] == money(
        Decimal(64) * Decimal("0.5") / 10**6 * Decimal("1.05")
    )
    assert report["fx"] == {
        "usd_to_eur": "1.05",
        "source": "catalog",
        "as_of": None,
        "estimated": True,
    }
    assert not any("total" in line.lower() for line in lines)  # no total presented as reliable
    assert any(vp.NOT_COUNTED in line for line in lines)


def test_simulation_defaults_to_the_providers_verified_models() -> None:
    report, code, _ = run(vp.Options("openai", []))
    expected = [m.id for m in shipped_catalog().verified_models("openai")]
    assert code == 0 and [m["model"] for m in report["models"]] == expected


def test_cli_simulation_builds_no_provider_and_writes_a_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: Any, **kwargs: Any) -> Any:
        class Registry:
            def get(self, name: str) -> Any:
                raise AssertionError("no provider may be built in a simulation")

        return Registry()

    monkeypatch.setattr(cli, "ProviderRegistry", explode)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    path = tmp_path / "report.json"
    assert cli.main(["verify-provider", "--model", LUNA, "--report", str(path)]) == 0
    text = path.read_text(encoding="utf-8")
    assert json.loads(text)["mode"] == "simulation"
    assert SECRET not in text and vp.PROBE not in text


# --- estimate, confirmation and the single generation --------------------------------


def test_estimate_uses_the_counted_tokens_and_the_output_limit() -> None:
    provider = FakeProvider(input_tokens=1234)
    report, code, _ = run(vp.Options("openai", [LUNA], execute=True), provider=provider)
    assert code == 0
    (luna,) = report["models"]
    rate = Decimal("1.05")
    estimated_input = Decimal(money(Decimal(1234) * Decimal("0.1") / 10**6 * rate))
    estimated_output = Decimal(money(Decimal(64) * Decimal("0.5") / 10**6 * rate))
    assert luna["input_tokens"] == 1234 and luna["max_output_tokens"] == 64
    assert luna["estimated_input_eur"] == str(estimated_input)
    assert luna["estimated_output_eur"] == str(estimated_output)
    assert luna["estimated_total_eur"] == str(estimated_input + estimated_output)
    # The count and the generation used the same request.
    (counted,), (generated,) = provider.count_requests, provider.requests
    assert counted == generated
    assert (generated.model, generated.max_output_tokens) == (LUNA, 64)
    assert generated.reasoning_effort == "medium"  # the catalog default, as in chat


def test_generation_happens_only_after_confirmation_and_once_per_model() -> None:
    provider = FakeProvider()
    confirm = Confirm(True, provider)
    report, code, _ = run(
        vp.Options("openai", [LUNA, TERRA], execute=True), provider=provider, confirm=confirm
    )
    assert code == 0 and statuses(report) == ["verified", "verified"]
    assert len(confirm.prompts) == 1 and confirm.requests_before == [0]  # nothing before it
    assert vp.CONFIRM_WORD in confirm.prompts[0]
    assert [r.model for r in provider.requests] == [LUNA, TERRA]  # one each
    assert report["models"][0]["usage"] == {"input_tokens": 1000, "output_tokens": 500}


def test_cancelling_the_confirmation_generates_nothing() -> None:
    provider = FakeProvider()
    report, code, lines = run(
        vp.Options("openai", [LUNA], execute=True), provider=provider, confirm=Confirm(False)
    )
    assert code == 1 and statuses(report) == ["cancelled"]
    assert provider.requests == [] and len(provider.count_requests) == 1
    assert any("Cancelled" in line for line in lines)


def test_an_estimate_above_the_limit_generates_nothing() -> None:
    provider = FakeProvider(input_tokens=1000)
    confirm = Confirm(True)
    report, code, _ = run(
        vp.Options("openai", [LUNA], execute=True, max_cost_eur=Decimal("0.000001")),
        provider=provider,
        confirm=confirm,
    )
    assert code == 1 and statuses(report) == ["cost_limit_exceeded"]
    assert "exceeds --max-cost-eur" in report["models"][0]["reason"]
    assert provider.requests == [] and confirm.prompts == []


def test_yes_skips_the_prompt_within_the_limit() -> None:
    provider = FakeProvider()
    confirm = Confirm(False)  # would cancel if asked
    report, code, _ = run(
        vp.Options("openai", [LUNA], execute=True, yes=True, max_cost_eur=Decimal("1")),
        provider=provider,
        confirm=confirm,
    )
    assert code == 0 and statuses(report) == ["verified"] and confirm.prompts == []


def test_a_failed_generation_is_reported_and_not_retried() -> None:
    provider = FakeProvider(script=[ProviderError("rate_limit", "openai", "429")])
    report, code, _ = run(vp.Options("openai", [LUNA, TERRA], execute=True), provider=provider)
    assert code == 1 and statuses(report) == ["failed", "failed"]
    assert report["models"][0]["error"] == {
        "kind": "rate_limit",
        "message": ProviderError("rate_limit", "openai").message,
    }
    assert [r.model for r in provider.requests] == [LUNA, TERRA]  # exactly one call each


def test_a_reply_without_usage_or_a_refusal_is_not_verified() -> None:
    for script, reason in (
        (reply("x", usage=None), "no usage"),
        (reply("no", stop="refusal"), "refused"),
    ):
        report, code, _ = run(
            vp.Options("openai", [LUNA], execute=True), provider=FakeProvider(script=script)
        )
        assert code == 1 and statuses(report) == ["failed"]
        assert reason in report["models"][0]["reason"]


# --- no reliable estimate, no generation ---------------------------------------------


@pytest.mark.parametrize(
    "counted",
    [ProviderError("unavailable", "openai", "boom"), 0, -1],
    ids=["counter-fails", "zero", "negative"],
)
def test_no_valid_count_means_no_generation(counted: Any) -> None:
    provider = FakeProvider(input_tokens=counted)
    confirm = Confirm(True)
    report, code, lines = run(
        vp.Options("openai", [LUNA], execute=True), provider=provider, confirm=confirm
    )
    assert code == 1 and statuses(report) == ["estimate_unavailable"]
    assert report["models"][0]["reason"].startswith("input token count failed")
    assert provider.requests == [] and confirm.prompts == []
    assert any("nothing was generated" in line for line in lines)


def test_a_provider_without_a_counter_is_never_called() -> None:
    class NoCounter:
        name = "openai"
        requests: list[Any] = []

        def stream(self, request: Any) -> Any:
            self.requests.append(request)
            raise AssertionError("must not generate")

    provider = NoCounter()
    report, code, _ = run(vp.Options("openai", [LUNA], execute=True), provider=provider)
    assert code == 1 and statuses(report) == ["estimate_unavailable"]
    assert report["models"][0]["reason"] == "the provider has no input token counter"
    assert provider.requests == []


def test_a_model_without_a_price_is_never_called() -> None:
    provider = FakeProvider()
    report, code, _ = run(vp.Options("openai", ["gpt-unknown"], execute=True), provider=provider)
    assert code == 1 and statuses(report) == ["estimate_unavailable"]
    assert "no price" in report["models"][0]["reason"]
    assert provider.requests == [] and provider.count_requests == []


def test_an_unverified_model_is_refused_without_any_call() -> None:
    provider = FakeProvider(name="anthropic")
    report, code, _ = run(
        vp.Options("anthropic", ["claude-opus-5-5"], execute=True),
        provider=provider,
        catalog=unverified_catalog,
    )
    assert code == 1 and statuses(report) == ["refused"]
    assert provider.requests == [] and provider.count_requests == []


def test_nothing_to_check_is_not_a_success() -> None:
    # A provider with no verified model: an empty run must not exit 0.
    report, code, _ = run(vp.Options("anthropic", []), catalog=unverified_catalog)
    assert code == 1 and report["models"] == []
    assert "no verified model" in report["error"]
    report, code, _ = run(vp.Options("mistral", []))
    assert code == 1 and "not in the pricing catalog" in report["error"]


def test_no_reliable_exchange_rate_means_no_call() -> None:
    def broken() -> Catalog:
        raise FXConfigError("AI_USD_TO_EUR", "must be between 0.5 and 2.0 EUR per USD.")

    report, code, _ = run(
        vp.Options("openai", [LUNA], execute=True), catalog=broken
    )  # get_provider would fail if reached
    assert code == 1 and statuses(report) == ["estimate_unavailable"]
    assert report["error"].startswith("estimate_unavailable") and "AI_USD_TO_EUR" in report["error"]
    assert report["fx"] is None


def test_an_unconfigured_provider_means_no_call() -> None:
    def not_configured(name: str) -> Any:
        raise ProviderError("not_configured", name)

    report, code = asyncio.run(
        vp.run(
            vp.Options("openai", [LUNA], execute=True),
            load_catalog=shipped_catalog,
            get_provider=not_configured,
            confirm=Confirm(True),
            now=lambda: NOW,
            request_timeout_seconds=30.0,
            out=lambda line: None,
        )
    )
    assert code == 1 and statuses(report) == ["estimate_unavailable"]
    assert report["models"][0]["error"]["kind"] == "not_configured"


# --- options, CLI exit codes and the report ------------------------------------------


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (vp.Options("openai", [], yes=True), "--yes is only valid with --execute"),
        (vp.Options("openai", [], execute=True, yes=True), "--yes requires --max-cost-eur"),
        (vp.Options("openai", [], max_cost_eur=Decimal("0")), "greater than zero"),
        (vp.Options("openai", [], report=vp.REPO_ROOT / "r.json"), "outside the repository"),
    ],
)
def test_invalid_options_are_refused(options: vp.Options, message: str) -> None:
    with pytest.raises(vp.UsageError, match=message):
        vp.check_options(options, {}, interactive=True)


@pytest.mark.parametrize("blocker", vp.LIVE_RUN_BLOCKERS)
def test_a_real_run_is_refused_in_ci_and_tests(blocker: str) -> None:
    options = vp.Options("openai", [], execute=True, yes=True, max_cost_eur=Decimal("1"))
    with pytest.raises(vp.UsageError, match="CI or a test run"):
        vp.check_options(options, {blocker: "1"}, interactive=True)
    vp.check_options(vp.Options("openai", []), {blocker: "1"}, interactive=False)  # simulation


def test_execute_without_a_terminal_needs_yes() -> None:
    with pytest.raises(vp.UsageError, match="interactive terminal"):
        vp.check_options(vp.Options("openai", [], execute=True), {}, interactive=False)
    vp.check_options(vp.Options("openai", [], execute=True), {}, interactive=True)


@pytest.mark.parametrize(
    "argv",
    [
        ["verify-provider", "--yes"],
        ["verify-provider", "--execute", "--yes"],
        ["verify-provider", "--max-cost-eur", "0"],
        ["verify-provider", "--execute"],  # refused: this is a test run
        ["verify-provider", "--report", str(vp.REPO_ROOT / "report.json")],
    ],
)
def test_cli_usage_errors_exit_2(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(argv) == 2
    assert capsys.readouterr().err.startswith("Error: ")


@pytest.mark.parametrize("amount", ["abc", "nan", "inf"])
def test_cli_rejects_a_malformed_amount(amount: str) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["verify-provider", "--max-cost-eur", amount])
    assert exc.value.code == 2


def test_cli_real_run_with_yes_writes_a_report_without_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The guard against tests is what this test lifts, so the run path itself is exercised.
    for name in vp.LIVE_RUN_BLOCKERS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    provider = FakeProvider()
    retries: list[int] = []

    def registry(settings: Settings, *, max_retries: int) -> FakeRegistry:
        retries.append(max_retries)
        return FakeRegistry(provider)

    monkeypatch.setattr(cli, "ProviderRegistry", registry)
    path = tmp_path / "out" / "report.json"
    argv = ["verify-provider", "--model", LUNA, "--execute", "--yes", "--max-cost-eur", "0.05"]
    assert cli.main([*argv, "--report", str(path)]) == 0
    assert retries == [0]  # no SDK retries for a billed check
    text = path.read_text(encoding="utf-8")
    report = json.loads(text)
    assert report["mode"] == "execute" and statuses(report) == ["verified"]
    assert len(provider.requests) == 1
    for forbidden in (SECRET, "sk-", "api_key", "Authorization", vp.PROBE):
        assert forbidden not in text


def test_cli_real_run_failure_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in vp.LIVE_RUN_BLOCKERS:
        monkeypatch.delenv(name, raising=False)
    provider = FakeProvider(input_tokens=ProviderError("timeout", "openai"))
    monkeypatch.setattr(
        cli, "ProviderRegistry", lambda settings, max_retries: FakeRegistry(provider)
    )
    argv = ["verify-provider", "--model", LUNA, "--execute", "--yes", "--max-cost-eur", "1"]
    assert cli.main([*argv, "--report", str(tmp_path / "r.json")]) == 1
    assert provider.requests == []


def test_default_report_path_is_outside_the_repository() -> None:
    path = vp.default_report_path(NOW)
    assert path.name == "verify-20261116T120000Z.json"
    assert not path.resolve().is_relative_to(vp.REPO_ROOT)


def test_repo_root_in_a_checkout_and_in_the_image() -> None:
    assert vp.repo_root(Path("/code/apps/backend/app/ai/x.py")) == Path("/code")
    assert vp.repo_root(Path("/srv/app/ai/x.py")) == Path("/srv")


def test_verify_provider_never_enables_caching() -> None:
    provider = FakeProvider()
    _, code, _ = run(vp.Options("openai", [LUNA], execute=True), provider=provider)
    assert code == 0
    assert provider.count_requests[0].cache is False
    assert provider.requests[0].cache is False
