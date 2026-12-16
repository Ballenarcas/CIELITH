from fastapi import FastAPI

from app.ai.providers.registry import ProviderRegistry
from app.ai.settings_service import (
    CatalogConfigError,
    check_ai_defaults,
    check_catalog_at_startup,
)
from app.api.deps import get_catalog
from app.api.v1 import api_router
from app.api.v1 import health as health_routes
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.time import utcnow

_PRICING_HINT = (
    "Check AI_USD_TO_EUR, AI_USD_TO_EUR_AS_OF, AI_FX_MARGIN, AI_FX_MAX_AGE_DAYS and the "
    "pricing catalog (AI_PRICING_FILE, or app/ai/pricing.json)."
)


def check_ai_pricing(settings: Settings) -> None:
    """Refuse to start with an invalid catalog or exchange-rate configuration.

    Otherwise the error would only appear on the first chat or settings request. A stale
    or undated rate is not an error: it is reported as an estimate.
    """
    try:
        catalog = get_catalog(settings)
    # ValueError also covers FXConfigError, pydantic's ValidationError and the legacy
    # `usd_to_eur` key; TypeError a non-Decimal rate; OSError an unreadable AI_PRICING_FILE.
    except (ValueError, TypeError, OSError) as error:
        raise RuntimeError(
            f"Invalid AI pricing or exchange-rate configuration: {error} {_PRICING_HINT}"
        ) from error
    # V2 and V5: every catalog provider has an adapter; no verification date is in the future.
    try:
        check_catalog_at_startup(catalog, ProviderRegistry(settings).names(), utcnow().date())
    except CatalogConfigError as error:
        raise RuntimeError(f"Invalid AI pricing catalog: {error} {_PRICING_HINT}") from error
    # V13 and V12: the default provider and its model must be verified. Never substituted.
    try:
        check_ai_defaults(settings, catalog)
    except CatalogConfigError as error:
        raise RuntimeError(f"Invalid AI default model configuration: {error}") from error


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    check_ai_pricing(settings)
    docs_enabled = settings.environment != "production"
    app = FastAPI(
        title=settings.app_name,
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
    )
    register_error_handlers(app)
    app.include_router(api_router, prefix="/api/v1")
    # Unversioned alias for container health checks and reverse proxies.
    app.include_router(health_routes.router)
    return app


app = create_app()
