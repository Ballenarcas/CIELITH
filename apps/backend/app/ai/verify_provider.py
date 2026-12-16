"""Operator-run check of catalog models against their provider.

Simulation is the default and touches no provider at all. With `execute`, each model's input
is counted by the provider's own counter, the cost is estimated from the catalog and the
effective exchange rate, the estimate is shown, and only after an explicit confirmation is
one minimal generation made per model. A model whose cost cannot be estimated is never
called. Nothing here writes to the catalog, the database or the provider configuration:
recording `live_access: verified` stays a separate, reviewed change.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from app.ai.pricing import Catalog, ModelPrice
from app.ai.providers.base import (
    ChatMessage,
    ChatProvider,
    Completed,
    GenerationRequest,
    ProviderError,
    Usage,
    checked_token_count,
    generate,
)

# Fixed, short and free of personal data. Never written to the report.
PROBE = "Reply with OK."
# Small, but enough for a reasoning model to answer at its default effort.
PROBE_MAX_OUTPUT_TOKENS = 64
CONFIRM_WORD = "verify"
NOT_COUNTED = "not calculated without network"
ESTIMATE_NOTE = (
    "Estimates from CIELITH's catalog prices and effective exchange rate. Not an invoice, a "
    "quote or a billing cap: the provider's invoice is the source of truth."
)
# Environment variables that mark CI or a test run, where a real call must never happen.
LIVE_RUN_BLOCKERS = ("CI", "GITHUB_ACTIONS", "PYTEST_CURRENT_TEST")


def repo_root(module: Path) -> Path:
    """The checkout that holds this module or, in the image, where only the backend is
    copied (/srv), the backend folder itself."""
    backend = module.parents[2]
    return backend.parents[1] if backend.parent.name == "apps" else backend


REPO_ROOT = repo_root(Path(__file__).resolve())

Status = Literal[
    "simulated",  # simulation: nothing was sent
    "verified",  # the generation succeeded and the provider reported usage
    "failed",  # the generation was sent and failed
    "refused",  # the model may not be used (unknown provider, unverified metadata)
    "estimate_unavailable",  # no reliable estimate, so no generation
    "cost_limit_exceeded",  # the estimate is above --max-cost-eur, so no generation
    "cancelled",  # the owner did not confirm, so no generation
]


class UsageError(ValueError):
    """Invalid options, or a run refused before anything happens (CLI exit code 2)."""


@dataclass
class Options:
    provider: str
    models: list[str]
    execute: bool = False
    yes: bool = False
    max_cost_eur: Decimal | None = None
    report: Path | None = None


@dataclass
class ModelCheck:
    provider: str
    model: str
    status: Status = "estimate_unavailable"
    reason: str | None = None
    checked_at: str | None = None
    max_output_tokens: int | None = None
    input_tokens: int | None = None
    estimated_input_eur: Decimal | None = None
    estimated_output_eur: Decimal | None = None
    usage: Usage | None = None
    stop_reason: str | None = None
    error_kind: str | None = None
    error_message: str | None = None
    price: ModelPrice | None = field(default=None, repr=False)

    @property
    def estimated_total_eur(self) -> Decimal | None:
        if self.estimated_input_eur is None or self.estimated_output_eur is None:
            return None
        return self.estimated_input_eur + self.estimated_output_eur

    def to_json(self) -> dict[str, Any]:
        def money(value: Decimal | None) -> str | None:
            return None if value is None else str(value)

        return {
            "provider": self.provider,
            "model": self.model,
            "checked_at": self.checked_at,
            "status": self.status,
            "reason": self.reason,
            "input_tokens": self.input_tokens,
            "input_tokens_note": NOT_COUNTED if self.status == "simulated" else None,
            "max_output_tokens": self.max_output_tokens,
            "estimated_input_eur": money(self.estimated_input_eur),
            "estimated_output_eur": money(self.estimated_output_eur),
            "estimated_total_eur": money(self.estimated_total_eur),
            "usage": None
            if self.usage is None
            else {
                "input_tokens": self.usage.input_tokens,
                "output_tokens": self.usage.output_tokens,
            },
            "stop_reason": self.stop_reason,
            "error": None
            if self.error_kind is None
            else {"kind": self.error_kind, "message": self.error_message},
        }


def check_options(options: Options, environ: Mapping[str, str], interactive: bool) -> None:
    """Refuse unsafe or contradictory options before any catalog, key or network use."""
    if options.yes and not options.execute:
        raise UsageError("--yes is only valid with --execute.")
    if options.yes and options.max_cost_eur is None:
        raise UsageError("--yes requires --max-cost-eur.")
    if options.max_cost_eur is not None and options.max_cost_eur <= 0:
        raise UsageError("--max-cost-eur must be greater than zero.")
    if options.report is not None and options.report.resolve().is_relative_to(REPO_ROOT):
        raise UsageError("The report must be written outside the repository.")
    if options.execute:
        blockers = [name for name in LIVE_RUN_BLOCKERS if environ.get(name)]
        if blockers:
            raise UsageError(
                f"Refusing a real provider call in CI or a test run ({', '.join(blockers)})."
            )
        if not options.yes and not interactive:
            raise UsageError(
                "--execute needs an interactive terminal to confirm, or --yes with --max-cost-eur."
            )


def default_report_path(now: datetime) -> Path:
    return Path.home() / "cielith-verify" / f"verify-{now.strftime('%Y%m%dT%H%M%SZ')}.json"


def _request(price: ModelPrice, max_output_tokens: int, timeout: float) -> GenerationRequest:
    return GenerationRequest(
        model=price.id,
        system=PROBE,
        messages=[ChatMessage("user", PROBE)],
        max_output_tokens=max_output_tokens,
        timeout_seconds=timeout,
        reasoning_effort=price.default_reasoning_effort,
    )


async def run(
    options: Options,
    *,
    load_catalog: Callable[[], Catalog],
    get_provider: Callable[[str], ChatProvider],
    confirm: Callable[[str], bool],
    now: Callable[[], datetime],
    request_timeout_seconds: float,
    out: Callable[[str], None],
) -> tuple[dict[str, Any], int]:
    """Run the checks. Returns the report and the exit code (0 only if every model passed)."""
    mode = "execute" if options.execute else "simulation"
    report: dict[str, Any] = {
        "tool": "verify-provider",
        "generated_at": now().isoformat(),
        "mode": mode,
        "provider": options.provider,
        "catalog_version": None,
        "fx": None,
        "max_cost_eur": None if options.max_cost_eur is None else str(options.max_cost_eur),
        "note": ESTIMATE_NOTE,
        "error": None,
        "models": [],
    }
    try:
        catalog = load_catalog()  # validates the catalog and resolves the exchange rate
    except (ValueError, TypeError, OSError) as exc:
        report["error"] = f"estimate_unavailable: catalog or exchange rate invalid ({exc})"
        report["models"] = [
            ModelCheck(options.provider, m, reason="catalog or exchange rate invalid").to_json()
            for m in options.models
        ]
        out(report["error"])
        return report, 1
    fx = catalog.fx
    report["catalog_version"] = catalog.version
    report["fx"] = {
        "usd_to_eur": str(fx.effective_rate),
        "source": fx.source,
        "as_of": None if fx.as_of is None else fx.as_of.isoformat(),
        "estimated": fx.estimated,
    }

    entry = catalog.providers.get(options.provider)
    if entry is None:
        report["error"] = f"Provider {options.provider} is not in the pricing catalog."
        out(report["error"])
        return report, 1
    model_ids = options.models or [m.id for m in catalog.verified_models(options.provider)]
    if not model_ids:
        report["error"] = f"Provider {options.provider} has no verified model to check."
        out(report["error"])
        return report, 1
    checks = [_prepare(catalog, options.provider, model_id, now) for model_id in model_ids]

    out(f"verify-provider ({mode}): {options.provider}, catalog {catalog.version}")
    out(f"Exchange rate: {fx.effective_rate} EUR per USD ({fx.source}, estimated={fx.estimated})")
    out(ESTIMATE_NOTE)

    if not options.execute:
        for check in checks:
            if check.price is not None:
                check.status = "simulated"
                check.reason = "simulation: no provider call was made"
            out(_line(check))
        report["models"] = [c.to_json() for c in checks]
        return report, 0 if all(c.status == "simulated" for c in checks) else 1

    ready = [c for c in checks if c.price is not None]
    provider: ChatProvider | None = None
    if ready:
        try:
            provider = get_provider(options.provider)
        except ProviderError as exc:
            for check in ready:
                check.reason = f"provider unavailable: {exc.kind}"
                check.error_kind, check.error_message = exc.kind, exc.message
                check.price = None
            ready = []
    if provider is not None and not callable(getattr(provider, "count_input_tokens", None)):
        for check in ready:
            check.reason = "the provider has no input token counter"
            check.price = None
        ready = []

    for check in ready:
        if provider is None or check.price is None or check.max_output_tokens is None:
            continue
        request = _request(check.price, check.max_output_tokens, request_timeout_seconds)
        try:
            # Checked again here: whatever the adapter, no count means no estimate.
            counted = await provider.count_input_tokens(request)
            check.input_tokens = checked_token_count(provider.name, counted)
        except ProviderError as exc:
            check.reason = f"input token count failed: {exc.kind}"
            check.error_kind, check.error_message = exc.kind, exc.message
            check.price = None
            continue
        check.estimated_input_eur = catalog.cost(check.price, Usage(check.input_tokens, 0))
    ready = [c for c in ready if c.price is not None]

    for check in checks:
        out(_line(check))
    report["models"] = [c.to_json() for c in checks]
    if not ready:
        out("No model has a reliable estimate; nothing was generated.")
        return report, 1

    total = sum((c.estimated_total_eur or Decimal(0) for c in ready), Decimal(0))
    out(f"Estimated total for {len(ready)} generation call(s): EUR {total} (an estimate only).")
    if options.max_cost_eur is not None and total > options.max_cost_eur:
        for check in ready:
            check.status = "cost_limit_exceeded"
            check.reason = (
                f"estimated total EUR {total} exceeds --max-cost-eur {options.max_cost_eur}"
            )
        out(f"Not run: the estimate exceeds --max-cost-eur {options.max_cost_eur}.")
        report["models"] = [c.to_json() for c in checks]
        return report, 1
    if not options.yes and not confirm(
        f"Type '{CONFIRM_WORD}' to make {len(ready)} generation call(s), estimated EUR {total}: "
    ):
        for check in ready:
            check.status, check.reason = "cancelled", "not confirmed"
        out("Cancelled: nothing was generated.")
        report["models"] = [c.to_json() for c in checks]
        return report, 1

    for check in ready:
        if provider is None or check.price is None or check.max_output_tokens is None:
            continue
        check.checked_at = now().isoformat()
        try:  # exactly one generation per model, never retried
            _, completed = await generate(
                provider, _request(check.price, check.max_output_tokens, request_timeout_seconds)
            )
        except ProviderError as exc:
            check.status, check.reason = "failed", f"generation failed: {exc.kind}"
            check.error_kind, check.error_message = exc.kind, exc.message
        else:
            _record(check, completed)
        out(f"{check.model}: {check.status}" + (f" ({check.reason})" if check.reason else ""))
    report["models"] = [c.to_json() for c in checks]
    return report, 0 if all(c.status == "verified" for c in checks) else 1


def _prepare(
    catalog: Catalog, provider: str, model_id: str, now: Callable[[], datetime]
) -> ModelCheck:
    check = ModelCheck(provider, model_id, checked_at=now().isoformat())
    price = catalog.find(provider, model_id)
    if price is None:
        check.reason = "no price: the model is not in the pricing catalog"
        return check
    if not catalog.is_verified(price):
        check.status, check.reason = "refused", "metadata_unverified: the model may not be used"
        return check
    if price.max_output_tokens is None:
        check.reason = "no max_output_tokens in the catalog, so the output cannot be bounded"
        return check
    check.max_output_tokens = min(PROBE_MAX_OUTPUT_TOKENS, price.max_output_tokens)
    check.estimated_output_eur = catalog.cost(price, Usage(0, check.max_output_tokens))
    check.price = price
    return check


def _record(check: ModelCheck, completed: Completed) -> None:
    check.stop_reason = completed.stop_reason
    check.usage = completed.usage
    if completed.usage is None:
        check.status, check.reason = "failed", "the provider reported no usage"
    elif completed.stop_reason == "refusal":
        check.status, check.reason = "failed", "the model refused the probe"
    else:  # a reply cut at the small probe limit still proves access
        check.status, check.reason = "verified", None


def _line(check: ModelCheck) -> str:
    output = (
        f"output EUR {check.estimated_output_eur} (<= {check.max_output_tokens} tokens)"
        if check.estimated_output_eur is not None
        else "output not estimated"
    )
    if check.status == "simulated":
        return f"- {check.model}: {output}; input {NOT_COUNTED}"
    if check.input_tokens is not None:
        return (
            f"- {check.model}: input {check.input_tokens} tokens, EUR {check.estimated_input_eur};"
            f" {output}; estimated EUR {check.estimated_total_eur}"
        )
    return f"- {check.model}: {check.status} ({check.reason})"


def write_report(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
