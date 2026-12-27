from fastapi import APIRouter, Request, Response

from app.api.deps import AuthDep, DbDep, SettingsDep, resolve_auth, verify_csrf
from app.core.client_ip import resolve_client_ip
from app.core.config import Settings
from app.modules.auth.schemas import (
    AuthStateResponse,
    LoginRequest,
    PasswordChange,
    RegisterRequest,
    RegistrationStatus,
)
from app.modules.auth.service import change_password, revoke_other_sessions, revoke_session
from app.modules.auth.service import login as do_login
from app.modules.auth.service import register as do_register
from app.modules.users.models import User
from app.modules.users.schemas import UserOut, UserSettingsOut
from app.modules.users.service import get_settings_for

router = APIRouter(prefix="/auth", tags=["auth"])


def _state(db: DbDep, user: User, csrf_token: str) -> AuthStateResponse:
    return AuthStateResponse(
        user=UserOut.model_validate(user),
        settings=UserSettingsOut.model_validate(get_settings_for(db, user.id)),
        csrf_token=csrf_token,
    )


def _set_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def _clear_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


def _client_ip(request: Request, settings: Settings) -> str:
    return resolve_client_ip(
        request.client.host if request.client else None,
        request.headers.get("x-forwarded-for"),
        settings.trusted_proxies,
    )


@router.get("/registration", response_model=RegistrationStatus)
def registration(settings: SettingsDep) -> RegistrationStatus:
    return RegistrationStatus(open=bool(settings.registration_code))


@router.post("/register", response_model=AuthStateResponse, status_code=201)
def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
) -> AuthStateResponse:
    result = do_register(
        db,
        email=body.email,
        password=body.password,
        display_name=body.display_name,
        code=body.code,
        client_ip=_client_ip(request, settings),
        settings=settings,
    )
    _set_cookie(response, settings, result.token)
    response.headers["Cache-Control"] = "no-store"
    state = _state(db, result.user, result.session.csrf_token)
    db.commit()
    return state


@router.post("/login", response_model=AuthStateResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
) -> AuthStateResponse:
    result = do_login(
        db,
        email=body.email,
        password=body.password,
        client_ip=_client_ip(request, settings),
        settings=settings,
    )
    _set_cookie(response, settings, result.token)
    response.headers["Cache-Control"] = "no-store"
    state = _state(db, result.user, result.session.csrf_token)
    db.commit()
    return state


@router.post("/logout", status_code=204)
def logout(request: Request, db: DbDep, settings: SettingsDep) -> Response:
    """Revoke the current session (idempotent) and clear the cookie."""
    response = Response(status_code=204)
    auth = resolve_auth(request, db, settings)
    if auth is not None:
        verify_csrf(request, auth.session)
        revoke_session(db, auth.session)
        db.commit()
    _clear_cookie(response, settings)
    return response


@router.post("/password", status_code=204)
def password(body: PasswordChange, auth: AuthDep, db: DbDep) -> Response:
    """Every other device has to sign in again with the new one."""
    change_password(db, auth.user, auth.session, current=body.current, new=body.new)
    db.commit()
    return Response(status_code=204)


@router.post("/sign-out-others", status_code=204)
def sign_out_others(auth: AuthDep, db: DbDep) -> Response:
    revoke_other_sessions(db, auth.session)
    db.commit()
    return Response(status_code=204)


@router.get("/me", response_model=AuthStateResponse)
def me(auth: AuthDep, db: DbDep, response: Response) -> AuthStateResponse:
    response.headers["Cache-Control"] = "no-store"
    state = _state(db, auth.user, auth.session.csrf_token)
    db.commit()  # settings row may have been created lazily
    return state
