# System Architecture

## Overview

A modular monolith in a monorepo, run as four containers (five with email) on one internal Docker network.

```
Browser ──► frontend (Vite dev server :5173) ──/api proxy──► backend (FastAPI :8000) ──► database (PostgreSQL)
                                                              worker (jobs) ──────────┤
                                           mail (optional, reads the inbox) ──────────┘
```

Only the backend, the worker and the optional mail reader, which share one image and code base, talk to the database. The frontend uses relative URLs (`/api/v1/...`); in development the Vite proxy forwards `/api` to `API_PROXY_TARGET`, and in production the web server of the frontend image (`apps/frontend/nginx.conf`) does the same, so no application code changes.

## Backend (`apps/backend/app`)

| Path | Responsibility |
|---|---|
| `main.py` | App factory: logging, error handlers, routers, `/api/v1` prefix |
| `api/v1/` | HTTP layer only: routing, status codes, and the transaction commit |
| `api/deps.py` | Auth dependencies: `CurrentUser`, `require_auth`, CSRF and Origin checks |
| `modules/` | Business logic, framework-independent (`health`, `users`, `auth`, `tasks`, `search`, `conversations`, `memories`, `events`, `notifications`, `push`, `reminders`, `mail`, `briefing`, `audit`). Each module owns its `models`, `schemas` (Pydantic), `service` and `errors` |
| `worker.py` | The background process: runs the jobs in `HANDLERS` and, in a second thread, looks every minute for events of the calendar that are about to start. No model calls |
| `mail_worker.py` | The process that reads the owner's inbox every 5 minutes and sorts what is new with the background model, which can then write drafts if the owner chose so. A second thread sends the replies the owner approved |
| `cli.py` | Operator commands (`create-user`, `create-push-key`, `protect-database`, `verify-provider`, `list-jobs`, `retry-job`, `verify-audit`; `seed-demo` and `simulate-event` for the demo) |
| `demo.py` | Synthetic data, calendar and inbox (each with an attack inside) and simulated events of the demo |
| `core/` | Settings (pydantic-settings), logging (plain or JSON), error envelope, `utcnow` |
| `database/` | SQLAlchemy engine, declarative `Base`, `get_db` session dependency |
| `ai/` | AI layer: provider adapters (Anthropic, OpenAI), pricing catalog, budget, chat orchestration, assistant tools (lookups and writes, with the undoable action log in `ai/actions.py`); `ai/calendar.py` fetches and parses the optional iCal feed (`CALENDAR_ICS_URL`, `CALENDAR_ICS_USER_EMAIL`). See [AI_FOUNDATION.md](AI_FOUNDATION.md) |

`GET /health` (and `/api/v1/health`) runs `SELECT 1` and returns `{"status","database"}`; it returns 503 when the database is unreachable and never exposes connection details. The unversioned alias exists for Docker health checks and proxies.

Errors are returned as `{"error": {"code": "...", "message": "..."}}`; unhandled exceptions are logged server-side and return a generic 500.

Migrations: Alembic (`apps/backend/alembic`), configured from the same settings as the app. Tables are described in [DATABASE.md](DATABASE.md).

### Transactions

Services only `flush()`; the caller commits once, when the whole operation has succeeded. Callers are route handlers, the CLI, AI tool rounds (one commit per round, each call in a savepoint) and the worker (a job and its result together). This keeps multi-step operations atomic. There are two exceptions: the session `last_seen_at` touch in `resolve_session`, which commits itself because it runs before any business logic and must persist on read-only requests, and the reading of the inbox in `mail/service.py`, which commits each email with the point it has reached.

### Module dependencies

`users` and `audit` depend on no other module. `tasks`, `conversations`, `memories` and `notifications` depend only on `users`; `search` uses `tasks`; `events` uses `notifications`; `push` uses `events` and `notifications`; `auth` uses `push`, to delete the device that signs out; `reminders` and `mail` use `events`, `notifications` and `push`; `briefing` uses those and `tasks`. `app/ai` sits above the modules (it uses `conversations`, `memories`, `reminders`, `tasks` and `users`), and no module imports `app/ai`. Nothing depends back. Shared helpers live in `core/` or `database/`, never in a feature module.

### API routes

All under `/api/v1`; state-changing requests pass the Origin check, and authenticated ones need `X-CSRF-Token`.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/health` (also unversioned `/health`) | none | Liveness and database check |
| POST | `/auth/login` | none | Open a session |
| GET | `/auth/registration` | none | Whether registration is open |
| POST | `/auth/register` | none | Create an account with the registration code |
| POST | `/auth/logout` | cookie + CSRF | Revoke the session |
| GET | `/auth/me` | cookie | Current user, settings, CSRF token |
| POST | `/auth/password` | cookie + CSRF | Change the password: `{"current", "new"}`. The other devices are signed out. 422 `wrong_password` |
| POST | `/auth/sign-out-others` | cookie + CSRF | Revoke every other session and stop the notices of their devices |
| GET, POST | `/tasks` | cookie (+ CSRF on POST) | List (status, open, due range, search) / create |
| GET, PATCH, DELETE | `/tasks/{id}` | cookie (+ CSRF on writes) | Read / update / delete an owned task |
| GET | `/search` | cookie | Tasks matching `q` |
| GET, POST | `/memories` | cookie (+ CSRF on POST) | List (search `q`, `pinned`) / create |
| GET, PATCH, DELETE | `/memories/{id}` | cookie (+ CSRF on writes) | Read / update (content, pinned) / delete an owned memory |
| GET, POST | `/conversations` | cookie (+ CSRF on POST) | List / create conversations |
| GET, PATCH, DELETE | `/conversations/{id}` | cookie (+ CSRF on writes) | Read / rename / delete |
| GET | `/conversations/{id}/messages` | cookie | Messages, newest first |
| POST | `/conversations/{id}/messages/stream` | cookie + CSRF | Send a message and stream the reply (server-sent events). `spoken: true` when nobody read the text first |
| GET, PATCH | `/ai/settings` | cookie (+ CSRF on PATCH) | Provider, model, effort, budget and limits; provider status without credentials; per-model availability and verification (see [AI_FOUNDATION.md](AI_FOUNDATION.md)) |
| PATCH | `/settings` | cookie + CSRF | Time zone, quiet hours, time of the daily briefing and how long before an event to tell; `/auth/me` returns the current ones |
| GET | `/notifications` | cookie | The notices of the bell, unread first (`Page` plus `unread`). The page asks every 30 seconds while it is visible |
| POST | `/notifications/read` | cookie + CSRF | Mark notices as read: `{"ids": [...]}` |
| POST | `/notifications/read-all` | cookie + CSRF | Mark as read those created until a moment: `{"until"}` |
| GET, POST | `/reminders` | cookie (+ CSRF on POST) | List those to come, soonest first / create one: `{"text", "at"}`, a local time in the user's time zone. 422 `reminder_in_past` |
| DELETE | `/reminders/{id}` | cookie + CSRF | Delete an owned reminder |
| GET | `/briefing` | cookie | What today has besides the tasks: `{items, emails, calendar_failed, calendar_incomplete}`. Reads the calendar, at most every 5 minutes, and never stores it in the database |
| GET | `/push` | cookie | `{public_key}`: what a browser needs to turn notifications on; null while the server cannot send them |
| PUT, DELETE | `/push/device` | cookie + CSRF | Turn them on (`{endpoint, p256dh, auth}`) or off for the browser of this session |
| GET | `/mail/status` | cookie | `{"set_up", "checked_at", "last_error", "stopped"}` of the inbox in use (`stopped`: no error, but nothing has read it for 15 minutes), `sorting_error` (why new email is not being sorted), and `importing`, `import_count` and `import_capped` of its older email |
| POST | `/mail/import` | cookie + CSRF | Ask the mail process for older email: `{"days": 7 or 30}`. 202 with the status. 409 `no_mailbox` / `import_in_progress` |
| GET | `/mail/emails` | cookie | Received email, newest first, without its text (`Page`); `category`, `bulk` and `q` (sender and subject) |
| GET | `/mail/emails/{id}` | cookie | One owned email with its text, `reply_to`, the names of its files (`attachments`), its `draft`, the `files` of the reply, `can_send` and the `replies` already approved |
| POST | `/mail/emails/{id}/draft` | cookie + CSRF | Have a model write the reply: `{"instructions"}`. It answers when the draft is complete. 409 `email_text_erased` / `background_off`, 502 `draft_failed` |
| PUT, DELETE | `/mail/emails/{id}/draft` | cookie + CSRF | Save the owner's text / delete the draft and its files. 409 `reply_in_progress` |
| POST | `/mail/emails/{id}/files` | cookie + CSRF | Add a file to the reply: the body is its content and `X-File-Name` its name, URL-encoded. 201. 413 `files_too_large` (15 MB together), 409 `too_many_files` (20) / `sending_off` / `reply_in_progress` |
| DELETE | `/mail/emails/{id}/files/{file_id}` | cookie + CSRF | Remove it. 409 `reply_in_progress` |
| GET | `/mail/emails/{id}/reply` | cookie | Exactly what sending the draft would send, and its `args_hash`. 409 `no_draft` / `sending_off` / `bad_recipient` |
| POST | `/mail/emails/{id}/reply` | cookie + CSRF | Approve it: `{"args_hash"}`. 202: the mail process sends it. 409 `reply_changed` / `reply_in_progress` |
| POST | `/ai/transcriptions` | cookie + CSRF | Turn a recording into `{"text", "language"}`; the body is the samples (one channel, 16 kHz, 16 bits, low byte first). 409 `dictation_off` / `provider_not_configured`, 413 `recording_too_long`, 502 `dictation_failed` |
| POST | `/ai/speech` | cookie + CSRF | Read `{"text", "language"}` aloud, 600 characters at most: a WAV file made on this server. 503 `voice_unavailable` |
| GET | `/ai/usage` | cookie | Estimated spending this month |
| GET | `/ai/actions?conversation_id=` | cookie | What the assistant changed in one owned conversation, oldest first (`Page`) |
| POST | `/ai/actions/{id}/undo` | cookie + CSRF | Undo one action; 404 `action_not_found`, 409 `action_already_undone` / `action_conflict` |
| GET | `/ai/approvals?conversation_id=` | cookie | What the assistant asked to do in one owned conversation, decided or not, oldest first (`Page`). One that waits to change a task or a memory has in `before` what the item has now |
| POST | `/ai/approvals/{id}/approve` | cookie + CSRF | Run the change: `{"args_hash"}` of the arguments shown. 404 `approval_not_found`, 409 `approval_already_decided` / `approval_expired` / `approval_mismatch` |
| POST | `/ai/approvals/{id}/deny` | cookie + CSRF | Refuse it; same errors, except the last |
| GET | `/ai/activity` | cookie | The user's audit entries, newest first (`Page`), with the name of the item while its conversation exists |
| GET | `/ai/activity/check` | cookie | `{"intact"}`: whether the whole audit log matches its hashes |

Details: [AUTHENTICATION.md](AUTHENTICATION.md), [TASKS_SEARCH.md](TASKS_SEARCH.md).

Errors use `{"error": {"code", "message"}}`. Only `model_not_verified` (422: the selected model's metadata is not verified) adds `details: {provider, model}`; no other error carries `details`, and `details` never contains credentials, prompts or another user's data. List endpoints share the `Page` response (`items`, `total`, `limit`, `offset`) and the `Limit`/`Offset` parameters from `api/deps.py`.

### Migrations

| Revision | Content |
|---|---|
| `0001` | `users`, `user_settings`, `sessions` |
| `0002` | `user_settings` defaults become `Europe/Madrid` / `es-ES` (existing rows untouched) |
| `0003` | `projects` |
| `0004` | `tasks`, `notes` |
| `0005` | `conversations`, `messages`, `usage_records`, `ai_settings` |
| `0007` | `memories` (revises `0005`; `0006` was never used) |
| `0008` | `assistant_actions` (revises `0007`) |
| `0009` | `memory` allowed in `assistant_actions.entity` (revises `0008`) |
| `0010` | Drops `projects`, `notes` and `tasks.project_id`, with their data |
| `0011` | `events`, `jobs` |
| `0012` | Quiet hours in `user_settings`; `jobs.urgent` |
| `0013` | `reminders`, `notifications`; `reminder` allowed in `assistant_actions.entity` |
| `0014` | `audit_log`, with its append-only trigger on PostgreSQL |
| `0015` | `approvals` |
| `0016` | `mailboxes` and `emails` |
| `0017` | Background model, its daily limit and the reservation of the chat in `ai_settings`; `usage_records.background` |
| `0018` | What the model said about each email, in `emails` |
| `0019` | `email_drafts` |
| `0020` | `email_replies`, and `send_from` in `mailboxes` |
| `0021` | `email_draft_files`, and `files` in `email_replies` |
| `0022` | `cache_read_tokens` and `cache_write_tokens` in `usage_records` |
| `0023` | `writer_provider` and `writer_model` in `ai_settings` |
| `0024` | `import_days`, `import_count` and `import_capped` in `mailboxes`, and `imported` in `emails` |
| `0025` | `reasoning_effort` in `ai_settings` |
| `0026` | `push_devices` |
| `0027` | Time of the daily briefing in `user_settings` |
| `0028` | `dictation_enabled` in `ai_settings` |
| `0029` | `spoken` in `messages`; more room for `provenance` in `audit_log` and `approvals` |
| `0030` | `personality` in `ai_settings` |
| `0031` | `pronunciation` in `ai_settings` |
| `0032` | `talk_provider` and `talk_model` in `ai_settings` |
| `0033` | Devices that outlive their session, `link` in `notifications`, why email is not being sorted in `mailboxes`, `draft_tried` in `emails`, `proposed` in `email_drafts`, `auto_draft` in `ai_settings` and `event_notice_minutes` in `user_settings` |

## Frontend (`apps/frontend/src`)

Routes: `/login`, `/` (dashboard), `/tasks`, `/mail/:emailId?` (received email, as plain text, and its reply: draft, approval and outcome), `/assistant/:conversationId?` (chat), `/memory`, `/activity` (the audit log, read-only) and `/settings` (AI settings, time zone and quiet hours); anything else renders a not-found page. All but `/login` sit behind `RequireAuth` and the app shell, which also hosts the command palette (Ctrl/Cmd+K) and the notification bell. The feature pages are loaded on demand (`React.lazy`, with a `Suspense` fallback inside the shell); sign-in, shell and overview are in the main bundle. Form controls share one style through `components/ui` (`Input`, `Textarea`, `Select`).


`api/` centralized fetch client (`ApiError`, error-envelope parsing) · `features/<name>/` API functions, hooks and components per feature (`auth`, `health`, `tasks`; see [TASKS_SEARCH.md](TASKS_SEARCH.md)) · `components/ui|layout` reusable pieces · `pages/` route components · `routes.tsx` route table (pages render inside a route error boundary, `RouteErrorPage`, so a crash keeps the shell) · `lib/env.ts` Zod-validated env.

## Decisions

- **React Router** over TanStack Router: simpler, sufficient for the current needs.
- **Tailwind v4** via `@tailwindcss/vite`; shadcn/ui is prepared (`components.json`, `cn` helper, CSS-variable theme tokens) but no components are generated yet.
- **psycopg 3** driver (`postgresql+psycopg`), the maintained successor to psycopg2.
- **TypeScript pinned to 6.x**: typescript-eslint does not yet support TS 7, and ESLint is required.
- **Migrations are run manually** in development, not on container start, to keep them explicit. In production the `migrate` container runs them before each start, after a copy.
- **Authentication**: opaque server-side sessions in HttpOnly cookies, not JWT; see [AUTHENTICATION.md](AUTHENTICATION.md) and [SECURITY.md](SECURITY.md).
- **No request-level auto-commit**: routes commit explicitly, so a transaction boundary is always visible in the code that owns it.
- **Multi-user readiness**: future tables must carry an owner `user_id` and every query must be scoped by it (`scope_to_owner`).

## Benchmarks

CI runs `infra/scripts/benchmark.py` with each change and fails over a limit ([ADR 0021](../adr/0021-production-hardening.md)). It fills the demo with invented data: 5,000 tasks, 5,000 emails, 2,000 memories and 300 conversations. This is the run of 2026-12-26, in Docker on a GitHub server. The times are those of the backend alone, without the network or a real model:

| | Half take less than | 95 of 100 take less than | Limit |
|---|---|---|---|
| Memory after starting | | 107 MB | 250 MB |
| Tasks, email, conversations, memories and the day | 8 ms | 9 ms | 300 ms |
| Search in everything | 10 ms | 12 ms | 300 ms |
| First words of an answer, without the model | 67 ms | 120 ms | 500 ms |
| Memory after all this | | 120 MB | 250 MB |
| Reading a sentence aloud | 2.2 s | 2.4 s | |
| Memory once the voice has been used | | 385 MB | |

The worker uses 94 MB and the mail process 99 MB. The voice stays in memory from the first time it speaks until the backend restarts.

## Known limitations

- The production stack ([HOMELAB.md](../deployment/HOMELAB.md)) saves the database every day and before each update, on the same disk unless `CIELITH_BACKUPS` says otherwise. The copies are not encrypted.
- The assistant can look up and change your tasks and reminders (every change is shown in the chat and can be undone; deleting, or changing anything after reading the calendar, needs your approval in the chat) and reads the memories you pin and the ones that share words with your message; it saves and edits memories when you state something lasting (shown in the chat and undoable) but cannot delete them, and cannot change settings, and its only network access is the optional calendar. At most 8 changes per message. Its spending figures are estimates, not a guaranteed cap. Details and further limits are in [AI_FOUNDATION.md](AI_FOUNDATION.md).
- The worker runs one job at a time. Only reminders, events about to start, email that needs a reply, approvals that wait, the daily briefing, notifications for each device and the simulated events of the demo create jobs. A handler that hangs is not interrupted; the only one that waits for the network, which sends notifications, has its own time limit.
- Email can be read and answered here, but not archived or marked as read, and its text is not searched. Only replies to one address, without a quote of the original or copies, and with 15 MB of files at most. Whether the Sent folder keeps them depends on the provider. While it cannot be sorted, for example because of the daily limit, it waits, and after an hour the owner is told. One mailbox, with a password (no OAuth, so no Outlook.com), and only its inbox. While the mail server cannot be reached there is no notice, only a line in the log.
- Tasks have no recurrence, reminders or time-of-day deadlines.
- Search is substring matching without ranking. Lists inside pages show one page (up to 100 rows) without a "load more" control.
- The interface is English only, while dates follow the user's locale, so a Spanish locale shows Spanish month and weekday names next to English labels.
- Unit tests run on in-memory SQLite; only `tests/integration` runs on PostgreSQL. PostgreSQL-specific behaviour (time zones, `ILIKE`, check constraints) is covered there, not in the unit suite.
- The login rate limiter, the AI request throttle and the one-reply-at-a-time guard are in memory and assume a single backend process (see [SECURITY.md](SECURITY.md)).
- The password can be changed in Settings by someone who knows it. There is no reset for a forgotten one.
- Validation errors return a generic `validation_error` without per-field details.
- The main frontend bundle is about 535 kB (166 kB gzipped), mostly vendor code.
