# Authentication

CIELITH uses opaque, server-side sessions carried in an HttpOnly cookie. There is no JWT: a single first-party app with one backend gains nothing from stateless tokens, and server-side sessions can be revoked immediately.

## Components

| Piece | Location |
|---|---|
| Models `User`, `UserSettings` | `app/modules/users/models.py` |
| Model `UserSession` | `app/modules/auth/models.py` |
| Argon2id hashing | `app/modules/users/passwords.py` |
| Login, session create/resolve/revoke | `app/modules/auth/service.py` |
| In-memory login rate limiter | `app/modules/auth/rate_limit.py` |
| Initial-user creation, `scope_to_owner` | `app/modules/users/service.py` |
| FastAPI dependencies (`CurrentUser`, CSRF, Origin) | `app/api/deps.py` |
| Routes | `app/api/v1/auth.py` |
| Bootstrap CLI | `app/cli.py` |
| Frontend | `apps/frontend/src/features/auth`, `pages/LoginPage.tsx` |

## API

| Method | Path | Auth | Notes |
|---|---|---|---|
| POST | `/api/v1/auth/login` | none | Body `{email, password}`. Sets the session cookie. Returns `{user, settings, csrf_token}` |
| GET | `/api/v1/auth/registration` | none | `{open}`: whether `REGISTRATION_CODE` is set |
| POST | `/api/v1/auth/register` | none | Body `{email, password, display_name, code}`. 201, creates the account, sets the session cookie, same body as login |
| POST | `/api/v1/auth/logout` | cookie + `X-CSRF-Token` | Revokes the session, clears the cookie, 204. Idempotent without a session |
| GET | `/api/v1/auth/me` | cookie | Same body as login; also how the SPA recovers its CSRF token after a reload |
| POST | `/api/v1/auth/password` | cookie + `X-CSRF-Token` | Body `{current, new}`. 204. Every other session of the user is revoked |
| POST | `/api/v1/auth/sign-out-others` | cookie + `X-CSRF-Token` | Revokes every other session of the user, 204 |

Errors use the standard envelope. Codes: `invalid_credentials` (401, the same message for unknown email, wrong password and inactive account), `not_authenticated` (401), `csrf_failed` (403), `rate_limited` (429 with `Retry-After`). Registration adds `registration_closed` (403), `invalid_registration_code` (403), `email_taken` (409, only after a correct code) and `validation_error` (422). Changing the password adds `wrong_password` (422, not 401, which would end the session in the page).

## Session lifecycle

1. **Bootstrap**: `python -m app.cli create-user` creates the first user and its settings row (es-ES / Europe/Madrid by default). Creation is serialized with a database advisory lock, so simultaneous runs cannot create two users.
1b. **Registration**: closed unless `REGISTRATION_CODE` is set (16 characters or more). Whoever sends the code can create an account. Wrong codes count against the login limiter's settings, per client IP. To close registration, empty the variable and restart.
2. **Login**: the rate limiter is checked, then the password is verified (a dummy hash is verified for unknown emails so timing does not reveal them). On success the backend generates a 256-bit random token and a separate CSRF token. Only `SHA-256(token)` is stored in `sessions.token_hash`. The raw token is sent once, in a `Set-Cookie` header. Hashes that need an upgrade are re-hashed on login. Rows expired for more than a day are purged.
3. **Each request**: the cookie is hashed and looked up. It is accepted only if the session is not revoked, `expires_at` is in the future, `last_seen_at` plus the idle timeout is in the future, and the user is active. `last_seen_at` is refreshed at most once a minute, except by `GET /notifications`: the page repeats it by itself, so it is not activity.
4. **Expiry**: absolute (`SESSION_TTL_MINUTES`) and idle (`SESSION_IDLE_TIMEOUT_MINUTES`). Expiry is not extended by activity beyond the absolute limit.
5. **Logout**: `sessions.revoked_at` is set, so a replayed copy of the cookie stops working immediately; the device stops getting notifications; the cookie is cleared in the browser.
6. **A lost device**: "Sign out my other devices" in Settings revokes every session except the one in use and deletes the addresses of the other devices, so they stop getting notices too. Changing the password does the same. It asks for the current one, with the limits of the login, so an unlocked device is not enough to take the account.
7. **Deactivation**: setting `users.is_active = false` invalidates all of that user's sessions on their next request.

## Cookie

`cielith_session` (`__Host-cielith_session` when Secure), `HttpOnly`, `Path=/`, no `Domain`, `SameSite` from `SESSION_COOKIE_SAMESITE` (default `lax`). `Secure` is on automatically in production, and production refuses to start with `SESSION_COOKIE_SECURE=false`. In production the app must be served over HTTPS.

## CSRF

Three layers protect state-changing requests (any method other than GET/HEAD/OPTIONS):
1. `SameSite` cookies.
2. **Origin check** on all of `/api/v1`: if an `Origin` header is present it must be in `ALLOWED_ORIGINS`. This also covers login CSRF.
3. **Synchronizer token** for authenticated routes: the `X-CSRF-Token` header must equal the session's `csrf_token` (constant-time comparison). The SPA keeps the token in memory only.

## Protecting routes and scoping data

```python
from app.api.deps import CurrentUser, DbDep

@router.get("/things")
def list_things(user: CurrentUser, db: DbDep):
    stmt = scope_to_owner(select(Thing), Thing.user_id, user)
```
`CurrentUser` returns 401 for anonymous, expired, revoked or inactive sessions, and enforces CSRF on unsafe methods. Pass the user (or its id) into `app/modules` services; every user-owned table has a `user_id` and every query filters by it.

## Frontend

`apiFetch` sends cookies (`credentials: same-origin`) and attaches `X-CSRF-Token` on unsafe methods. `useCurrentUser` (TanStack Query, key `['auth','me']`) is the single source of auth state; `RequireAuth` guards routes. A `not_authenticated` response from any request after sign-in clears the auth state, shows "Your session has expired" and routes to `/login`; signing in again returns to the same page, with what was being written. What another person was writing is forgotten. Nothing is stored in `localStorage` or `sessionStorage`.
