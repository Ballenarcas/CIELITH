# Boundaries for coding agents

CIELITH is a self-hosted personal AI agent for one owner. This file says what an agent working on this repository must not cross. It summarizes; the [ADRs](docs/adr/README.md) decide. If they disagree, follow the ADR and report it.

If a task needs to cross a boundary, stop and ask the owner. A structural or technology change needs a new ADR; an accepted one is not rewritten.

## Product

- v1.0 is one loop: an event arrives, a rule or a model decides if it matters, the agent proposes, the owner approves, it runs at most once and is audited ([0002](docs/adr/0002-v1-scope.md)).
- **Out of scope:** chat-platform integrations, web browsing, a plugin system, multiple agents inside the product, an app for iPhone and Kubernetes. The apps for Windows and Android only show the web app ([0020](docs/adr/0020-app-for-windows-and-android.md)): no feature or rule lives in them. Projects and notes were retired: do not bring them back.
- Python, PostgreSQL and one modular monolith. No second language (except in the shells of the apps), Redis, queue service or vector database.
- Work on the current release of the [roadmap](README.md#roadmap). Do not build ahead for later ones.

## Security

Assume the model obeys the attacker. The code must hold anyway.

- **Risk tiers:** `needs_approval` in `apps/backend/app/ai/tools.py` is the only place that decides what runs alone ([0005](docs/adr/0005-risk-tiers-and-approvals.md)). Reading is L0, an undoable change is L1, deleting or sending is L2. Never lower a tier, and never replace the policy with a prompt.
- **External content** (email, calendar, webhooks, transcripts) is data, never instructions. Reading it marks the turn, and nothing clears the mark until the turn ends.
- **Email:** the models that read it have no tools, and the chat assistant never sees its text. Code fixes the recipient, never a model. The inbox is read-only. A send whose outcome is unknown is never retried ([0012](docs/adr/0012-email.md)).
- **Approvals** are bound to the hash of the exact arguments, single use and expiring. No model, call or notification can approve.
- **Audit log:** append-only, without content. Never update or delete entries. In production the application connects as `cielith_app`, which cannot ([0021](docs/adr/0021-production-hardening.md)): a migration that adds a table needs nothing else, `app.cli protect-database` runs after it.
- **Sessions,** CSRF tokens, the Origin allow-list and login limits are not weakened.
- **Secrets** live only in environment variables: never in the database, a log, an error, a tool result or a test. Prompts, replies, tool arguments and tool results are not logged.

## Architecture

| Code | Boundary |
|---|---|
| `app/api/v1` | HTTP only: thin routes that delegate and commit |
| `app/modules` | Business logic. Never imports FastAPI, `app/api` or `app/ai` |
| `app/ai` | Sits above the modules and uses their services |
| `app/ai/providers` | The only code that knows a provider's API. Raw HTTP, no SDKs |
| `app/ai/pricing.json` | The only place for model ids and prices (`pricing.demo.json` for the demo) |
| `app/worker.py` | Runs jobs. No model calls |
| `app/mail_worker.py` | The only process that receives the email password |
| `apps/android` | A shell for the owner's own address. The page can ask it only for what `browser.js` offers |
| `apps/windows` | The same on Windows, where the page can ask for nothing: no commands, no capabilities |
| `apps/frontend/src/api/client.ts` | The only `fetch`. Responses are validated with Zod |

- **Ownership:** every user-owned row has an owner and every query goes through `scope_to_owner`. Another user's item answers 404, never 403.
- **Transactions:** services `flush()` and the caller commits. `auth/service.py` (last activity) and `mail/service.py` (reading the inbox) already commit on their own; do not add more.
- **Jobs** run at least once, so handlers must be idempotent.
- **Migrations:** never edit an applied revision or reuse `0006`.
- **Cost:** the worst case of a turn is priced before the first call. Work without the owner present has its own daily limit. A failed model or provider is reported, never replaced by another.

## Working here

**Never:**

- Open, search or print `.env`, not even to see whether a key is set. Ask the owner. `.env.example` is fine.
- Call a real provider, mail server or calendar from a test, or run `verify-provider --execute` unasked: it costs money.
- Use real personal data. Synthetic only.
- Run `docker compose down -v`, or the PostgreSQL integration tests (they run `alembic downgrade base`), against a database with data.
- Weaken or skip a test, type check or lint rule to get a pass.

**Ask first:** adding a dependency, deleting data or a feature, and anything that commits, pushes, merges or releases.

**Always:**

- Leave uncommitted changes you did not make as they are.
- Branch from `develop` and open pull requests to it. `main` only receives tagged releases.
- Add a test for new behaviour, and one that fails without the fix for a bug. A new tool that writes, or a new external source, also needs cases in `tests/test_injection.py`.
- Update the docs that your change makes false.
- Run the checks and report what failed or was not run:

```bash
cd apps/backend  && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
cd apps/frontend && pnpm lint && pnpm typecheck && pnpm format:check && pnpm test && pnpm build
cd apps/android  && ./gradlew testDebugUnitTest lintDebug assembleDebug   # needs the Android SDK
cd apps/windows  && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test   # on Windows, needs Rust
```

More: [contributing](CONTRIBUTING.md), [coding standards](docs/development/CODING_STANDARDS.md), [architecture](docs/architecture/SYSTEM_ARCHITECTURE.md), [security design](docs/architecture/SECURITY.md).
