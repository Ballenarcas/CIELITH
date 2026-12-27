# Development Setup

## Prerequisites
- Docker Desktop (Compose v2) — for the full stack.
- Node 22 and pnpm 10 (`npm i -g pnpm@10`) — frontend tooling outside Docker.
- Python 3.12+ and [uv](https://docs.astral.sh/uv/) — backend tooling outside Docker.
- Git.

## Environment variables

Copy `.env.example` to `.env` at the repo root (`Copy-Item .env.example .env` in PowerShell) and set `POSTGRES_PASSWORD`.

| Variable | Default | Purpose |
|---|---|---|
| `POSTGRES_PASSWORD` | none (required) | Database password; Compose refuses to start without it |
| `POSTGRES_DB` / `POSTGRES_USER` | `cielith` | Database name / user |
| `LOG_LEVEL` | `INFO` | Backend log level |
| `LOG_JSON` | `false` | Emit backend logs as JSON |
| `SESSION_TTL_MINUTES` | `10080` | Absolute session lifetime (7 days) |
| `SESSION_IDLE_TIMEOUT_MINUTES` | `1440` | Session expires after this much inactivity |
| `SESSION_COOKIE_SECURE` | unset | `true`/`false`; unset means Secure when `ENVIRONMENT=production`. `false` is rejected in production |
| `SESSION_COOKIE_SAMESITE` | `lax` | `lax` or `strict` |
| `ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Origins allowed to send state-changing requests; set to your public origin in production |
| `LOGIN_MAX_ATTEMPTS` / `LOGIN_WINDOW_SECONDS` | `5` / `900` | Failed logins per IP and per email before HTTP 429 |
| `TRUSTED_PROXY_IPS` | empty | IPs/CIDRs of your reverse proxy whose `X-Forwarded-For` is trusted. Empty trusts nothing. See [SECURITY.md](../architecture/SECURITY.md) |
| `CIELITH_BOOTSTRAP_PASSWORD` | unset | Optional, read only by `create-user` (prefer the hidden prompt) |
| `CALENDAR_ICS_URL` / `CALENDAR_ICS_USER_EMAIL` | empty | Optional iCal calendar for the assistant (see below). Both are required together; empty is off |
| `PUSH_PRIVATE_KEY` | empty | Optional: signs the notifications that arrive with the app closed. Made with `python -m app.cli create-push-key`; empty is off. They need the built frontend and HTTPS or `localhost`, so not `pnpm dev` |
| `MAIL_IMAP_HOST` / `MAIL_IMAP_PORT` / `MAIL_USERNAME` / `MAIL_PASSWORD` / `MAIL_USER_EMAIL` | empty (port `993`) | Optional inbox to read (see below). All but the port are required together; empty is off |
| `MAIL_SMTP_HOST` / `MAIL_SMTP_PORT` | empty / `465` | Optional: also sends the replies you approve. Port 465 starts encrypted; any other must offer STARTTLS |
| `COMPOSE_PROFILES` | unset | `mail` also starts the `mail` service |
| `FRONTEND_HOST_PORT` / `BACKEND_HOST_PORT` / `DB_HOST_PORT` | 5173 / 8000 / 5432 | Host ports, all bound to 127.0.0.1 |

Compose passes `ENVIRONMENT`, `LOG_LEVEL`, `LOG_JSON`, `POSTGRES_HOST` and `POSTGRES_PORT` to the backend. Outside Docker, the backend loads `.env` from `apps/backend` and from the repository root; `apps/backend/.env` wins if both exist, so the root `.env` created above is used automatically. The frontend reads `VITE_API_BASE_URL` (default `/api/v1`) and the dev-server variable `API_PROXY_TARGET` (default `http://localhost:8000`).

### Calendar (optional)

To let the assistant read your calendar, and to be told before an event starts: copy its private iCal subscription link (most calendar apps offer one), put it in `.env` as `CALENDAR_ICS_URL` (`https://`, `webcal://` and `webcals://` are accepted; separate several links with spaces), set `CALENDAR_ICS_USER_EMAIL` to the email of your CIELITH account, and restart the backend and the worker (`docker compose up -d backend worker`). Only that account gets the tool. The link is a secret: anyone who has it can read your calendar, so keep it in `.env` only and never commit or paste it anywhere. Leave both empty to turn it off.

### Email (optional)

CIELITH can read one inbox over IMAP, without changing it. It stores what arrives from then on and shows it on the Email page.

1. Create an app password at your mail provider. Gmail needs 2-Step Verification for it, and a work or school account may not allow it. Outlook.com does not accept passwords. The password opens the whole mailbox, so a separate account is safer.
2. In `.env`, set `MAIL_IMAP_HOST` (for Gmail, `imap.gmail.com`), `MAIL_USERNAME`, `MAIL_PASSWORD` (without spaces), `MAIL_USER_EMAIL` (your CIELITH account) and `COMPOSE_PROFILES=mail`.
3. Run `docker compose up -d` and then `docker compose logs mail`: it must say `Mail: connected`. If the password is rejected, the bell says so.
4. To be told in the bell when an email needs a reply, choose a model under Email in Settings. New email is then sent to its provider; until you choose one, no model reads it. That model, or another you choose there, drafts replies when you ask on the Email page, or before you ask if you turn it on there.
5. Only what arrives after connecting is read. To bring the last 7 or 30 days, press Import older email on the Email page.
6. To send the replies you approve, set `MAIL_SMTP_HOST` (for Gmail, `smtp.gmail.com`), with your whole address as `MAIL_USERNAME`, and run `docker compose up -d` again. Without it you can only write drafts.

To stop, remove `COMPOSE_PROFILES=mail` and run `docker compose rm -sf mail`.

## Run the full stack
```bash
docker compose up --build        # add -d to run in the background
docker compose exec backend alembic upgrade head
```

## Create the first user (bootstrap)

After migrating, create the first user from the CLI. To let other accounts be created from the web, set `REGISTRATION_CODE` (16+ characters) in `.env` and run `docker compose up -d backend`; the sign-in page then offers "Create an account".
```bash
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.cli create-user --email you@example.com --name "Your Name"
```
The password is requested at a hidden prompt (twice) and is never a command-line argument, so it is not stored in shell history or process listings. Alternatives for scripting: `--password-stdin` (pipe it in) or the `CIELITH_BOOTSTRAP_PASSWORD` environment variable. Passwords must be 12-128 characters. The command refuses to run if any user already exists. Without Docker: `cd apps/backend && uv run python -m app.cli create-user ...`.

To check the catalog models against the provider, run `verify-provider`; see [AI_FOUNDATION.md](../architecture/AI_FOUNDATION.md#live-verification-verify-provider). Without `--execute` it sends nothing.

## Run tools without Docker
Backend (it starts without a database; PostgreSQL is needed for a healthy `/health` response and for migrations):
```bash
cd apps/backend
uv sync
uv run uvicorn app.main:app --reload
```
Frontend:
```bash
cd apps/frontend
pnpm install
pnpm dev
```

## Tests and checks
```bash
cd apps/backend  && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
cd apps/frontend && pnpm lint && pnpm typecheck && pnpm format:check && pnpm test
```
Backend unit tests do not require PostgreSQL: they use in-memory SQLite and override `get_db`.

### PostgreSQL integration tests
They exercise migrations and concurrency on a real database and are skipped unless `RUN_POSTGRES_TESTS=1`. **They run `alembic downgrade base`, so use a disposable database** (for example the Compose one on a scratch name):
```bash
cd apps/backend
RUN_POSTGRES_TESTS=1 POSTGRES_HOST=localhost POSTGRES_PASSWORD=... uv run pytest tests/integration
uv run alembic check      # models vs migrations
```
CI runs these in the `backend-postgres` job. The `docker` job builds the images and uses the demo end to end, `secrets` scans the whole history with gitleaks, and the dependency audits run in `backend` and `frontend`.

## Migrations
```bash
docker compose exec backend alembic upgrade head
docker compose exec backend alembic revision --autogenerate -m "describe change"
docker compose exec backend alembic current
```
`apps/backend/alembic` is bind-mounted into the backend container, so generated revisions appear in your working tree. On Linux hosts the container user (uid 10001) may need write access to that directory.

## Logs, stop, restart
```bash
docker compose logs -f backend      # or worker / frontend / database
docker compose stop                 # stop, keep containers
docker compose start                # start again
docker compose restart backend
docker compose down                 # remove containers, keep database volume
docker compose down -v              # also delete the database volume
```
