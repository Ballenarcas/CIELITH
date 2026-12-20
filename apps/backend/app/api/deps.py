from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query, Request
from sqlalchemy.orm import Session

from app.ai.fx import FXConfig, resolve_fx_rate
from app.ai.pricing import Catalog, load_catalog
from app.core.config import Settings, get_settings
from app.core.time import utcnow
from app.database.session import get_db
from app.modules.auth.errors import CsrfError, NotAuthenticatedError
from app.modules.auth.models import UserSession
from app.modules.auth.service import resolve_session, tokens_match
from app.modules.users.models import User

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "X-CSRF-Token"

SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]


def get_catalog(settings: SettingsDep) -> Catalog:
    """The pricing catalog with today's effective USD->EUR rate attached."""
    catalog = load_catalog(settings.ai_pricing_file)
    fx = resolve_fx_rate(
        FXConfig(
            env_rate=settings.ai_usd_to_eur,
            env_as_of=settings.ai_usd_to_eur_as_of,
            env_margin=settings.ai_fx_margin,
            max_age_days=settings.ai_fx_max_age_days,
            catalog_rate=catalog.currency.base_usd_to_eur,
            catalog_as_of=catalog.currency.as_of,
            catalog_reference=catalog.currency.reference,
            catalog_margin=catalog.currency.conservative_margin,
        ),
        today=utcnow().date(),
    )
    return catalog.with_fx(fx)


# Pagination query parameters shared by every list endpoint.
MAX_PAGE_SIZE = 100
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Offset = Annotated[int, Query(ge=0)]


def verify_origin(request: Request, settings: SettingsDep) -> None:
    """Reject state-changing browser requests that come from a foreign origin.

    Browsers always send Origin on cross-origin and POST requests. Non-browser
    clients may omit it; they still need the CSRF token to use a session.
    """
    if request.method in SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is not None and origin.rstrip("/") not in settings.allowed_origin_list:
        raise CsrfError("Request origin is not allowed.")


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession


def resolve_auth(
    request: Request, db: Session, settings: Settings, *, touch: bool = True
) -> AuthContext | None:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    resolved = resolve_session(db, token, settings, touch=touch)
    return AuthContext(*resolved) if resolved else None


def verify_csrf(request: Request, session: UserSession) -> None:
    if request.method in SAFE_METHODS:
        return
    supplied = request.headers.get(CSRF_HEADER)
    if not supplied or not tokens_match(supplied, session.csrf_token):
        raise CsrfError("Missing or invalid CSRF token.")


def require_auth(request: Request, db: DbDep, settings: SettingsDep) -> AuthContext:
    """Require a valid, active session (and a CSRF token on state-changing requests)."""
    auth = resolve_auth(request, db, settings)
    if auth is None:
        raise NotAuthenticatedError("Authentication required.")
    verify_csrf(request, auth.session)
    return auth


AuthDep = Annotated[AuthContext, Depends(require_auth)]


def current_user(auth: AuthDep) -> User:
    """The authenticated, active user. Inject into routes and pass to services."""
    return auth.user


CurrentUser = Annotated[User, Depends(current_user)]


def polling_user(request: Request, db: DbDep, settings: SettingsDep) -> User:
    """Like `current_user`, for a GET that the page repeats by itself: it is not activity."""
    auth = resolve_auth(request, db, settings, touch=False)
    if auth is None:
        raise NotAuthenticatedError("Authentication required.")
    return auth.user
