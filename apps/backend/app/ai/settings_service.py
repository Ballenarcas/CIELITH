"""Per-user AI settings, model availability and verified defaults.

Nothing here ever substitutes one model or provider for another: an unknown, unverified or
unconfigured choice is refused or reported, never replaced.
"""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.errors import (
    ModelNotVerifiedError,
    ProviderNotConfiguredError,
    UnknownModelError,
    UnsupportedEffortError,
)
from app.ai.models import MAX_OUTPUT_TOKENS, MIN_OUTPUT_TOKENS, AiSettings
from app.ai.pricing import Catalog, ModelPrice, TranscriptionPrice
from app.ai.providers.registry import ProviderRegistry
from app.core.config import Settings
from app.modules.users.models import User

_PLAIN_FIELDS = (
    "reasoning_effort",
    "monthly_budget_eur",
    "hard_limit_enabled",
    "max_output_tokens",
    "background_daily_eur",
    "auto_draft",
    "dictation_enabled",
    "personality",
    "pronunciation",
)
# Each has a provider and a model that change together.
_ROLES = ("background", "writer", "talk")
UPDATABLE_FIELDS = frozenset(
    {"provider", "model", *_PLAIN_FIELDS}
    | {f"{role}_{part}" for role in _ROLES for part in ("provider", "model")}
)
UnavailableReason = Literal["metadata_unverified", "provider_not_configured"]


class CatalogConfigError(ValueError):
    """The configured defaults do not match the catalog. Startup refuses to continue."""


def availability(
    registry: ProviderRegistry, catalog: Catalog, provider: str, price: ModelPrice
) -> tuple[bool, UnavailableReason | None]:
    """V10: available = metadata verified AND provider configured; unverified wins."""
    if not catalog.is_verified(price):
        return False, "metadata_unverified"
    if not registry.is_configured(provider):
        return False, "provider_not_configured"
    return True, None


def configured_model(config: Settings, provider: str) -> str:
    """The model id the environment names for a provider (it may be unknown or unverified)."""
    return {
        "anthropic": config.ai_anthropic_model,
        "openai": config.ai_openai_model,
        "mock": "mock-1",
    }.get(provider, "")


def default_model(config: Settings, catalog: Catalog, provider: str) -> str | None:
    """V12: the configured model, only if it is in the catalog and verified; never another."""
    model = configured_model(config, provider)
    price = catalog.find(provider, model)
    return model if price is not None and catalog.is_verified(price) else None


def check_ai_defaults(config: Settings, catalog: Catalog) -> None:
    """V13 and V12 for the default provider. Raises CatalogConfigError naming the variable.

    The other provider's configured model is tolerated even if unverified: that provider
    simply has no selectable default until it is verified.
    """
    provider = config.ai_default_provider
    if provider not in catalog.providers or not catalog.verified_models(provider):
        raise CatalogConfigError(
            f"AI_DEFAULT_PROVIDER={provider} has no model with verified metadata in the "
            "pricing catalog; choose a provider that has one."
        )
    variable = f"AI_{provider.upper()}_MODEL"
    model = configured_model(config, provider)
    price = catalog.find(provider, model)
    if price is None:
        raise CatalogConfigError(
            f"{variable}={model} is not a model of provider {provider} in the pricing catalog."
        )
    if not catalog.is_verified(price):
        raise CatalogConfigError(
            f"{variable}={model} has unverified metadata; the default model must be verified."
        )


def check_catalog_at_startup(catalog: Catalog, adapters: Iterable[str], today: date) -> None:
    """V2 and V5, which need the registered adapters and today's date; the catalog
    validator stays pure, so test catalogs may use made-up providers."""
    missing = sorted(set(catalog.providers) - set(adapters))
    if missing:
        raise CatalogConfigError(
            f"Pricing catalog provider(s) {', '.join(missing)} have no registered adapter (V2)."
        )
    for provider_id, entry in catalog.providers.items():
        listed: list[ModelPrice | TranscriptionPrice] = [*entry.models]
        if entry.transcription is not None:
            listed.append(entry.transcription)
        for model in listed:
            checked = model.verification.last_checked_on
            if checked is not None and checked > today:
                raise CatalogConfigError(
                    f"Model {provider_id}/{model.id} has last_checked_on {checked}, which is in "
                    "the future (V5)."
                )


def get_ai_settings(db: Session, user: User, config: Settings, catalog: Catalog) -> AiSettings:
    """The user's AI settings, created from the verified environment defaults on first use.

    An existing row is returned as stored, even if its model is no longer available.
    """
    settings = db.get(AiSettings, user.id)
    if settings is None:
        provider = config.ai_default_provider
        model = default_model(config, catalog, provider)
        if model is None:  # startup's check_ai_defaults prevents this
            raise CatalogConfigError(
                f"AI_DEFAULT_PROVIDER={provider} has no verified default model."
            )
        settings = AiSettings(
            user_id=user.id,
            provider=provider,
            model=model,
            monthly_budget_eur=Decimal(str(config.ai_monthly_budget_eur)),
            hard_limit_enabled=True,
            max_output_tokens=min(
                max(config.ai_max_output_tokens, MIN_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS
            ),
        )
        try:
            # The page opens with several requests at once: the primary key decides which one
            # creates the row, and the savepoint keeps the transaction of the others usable.
            with db.begin_nested():
                db.add(settings)
        except IntegrityError:
            stored = db.get(AiSettings, user.id)
            if stored is None:  # refused for another reason than being a repeat
                raise
            return stored
    return settings


def _check_selectable(
    provider: str, model: str, catalog: Catalog, registry: ProviderRegistry
) -> None:
    price = catalog.find(provider, model)
    if price is None:
        raise UnknownModelError(
            f"{model} is not a model of provider {provider} in the pricing catalog."
        )
    if not catalog.is_verified(price):
        raise ModelNotVerifiedError(provider, model, price.label)
    if not registry.is_configured(provider):
        raise ProviderNotConfiguredError(
            f"The {provider} provider has no API key configured on the server."
        )


def update_ai_settings(
    db: Session,
    user: User,
    changes: dict[str, Any],
    *,
    config: Settings,
    catalog: Catalog,
    registry: ProviderRegistry,
) -> AiSettings:
    """Apply a partial update. `changes` holds only the fields the client sent.

    A provider/model change is checked in a fixed order — unknown_model, then
    model_not_verified, then provider_not_configured — and nothing is written on refusal.
    The effort must be one the resulting model offers; changing to a model without the stored
    one returns it to the default.
    A change that touches only the budget or limits leaves the stored selection as it is.
    """
    unknown = changes.keys() - UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"Not updatable: {sorted(unknown)}")
    settings = get_ai_settings(db, user, config, catalog)

    for role in _ROLES:
        if changes.get(f"{role}_model") is not None:
            _check_selectable(
                changes[f"{role}_provider"], changes[f"{role}_model"], catalog, registry
            )

    provider, model = settings.provider, settings.model
    switching = "provider" in changes or "model" in changes
    if switching:
        provider = changes.get("provider", settings.provider)
        if provider not in catalog.providers:
            raise UnknownModelError(f"Unknown provider: {provider}.")
        if "model" in changes:
            model = changes["model"]
        elif provider != settings.provider:
            # The provider's configured model, as named; never a substitute.
            model = configured_model(config, provider)
        _check_selectable(provider, model, catalog, registry)

    effort = changes.get("reasoning_effort", settings.reasoning_effort)
    price = catalog.find(provider, model)
    if effort is not None and effort not in ((price and price.reasoning_efforts) or ()):
        if "reasoning_effort" in changes:
            raise UnsupportedEffortError(f"{model} does not offer the effort {effort}.")
        if switching:
            changes = {**changes, "reasoning_effort": None}

    settings.provider, settings.model = provider, model

    for field in UPDATABLE_FIELDS - {"provider", "model"}:
        if field in changes:
            setattr(settings, field, changes[field])
    db.flush()
    return settings
