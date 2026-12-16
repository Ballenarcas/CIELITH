# 0001. Adopt ADRs; retire the previous decision log and guardrails

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.1.0

## Context

Rules were spread over a 33-entry decision log, a guardrails document, agent instructions and per-task files, about 7,000 lines. Several of them forbid what the project is now for: background jobs, queues, integrations and embeddings.

## Options

1. Keep the old documents and amend them.
2. Keep them as history next to the ADRs.
3. Replace them with ADRs and carry over only the rules that still hold.

## Decision

Option 3. `CONTRIBUTING.md` holds the working rules and `docs/adr/` holds the decisions. These rules carry over and stay binding:

- **Ownership:** every user-owned row has an owner and every query goes through `scope_to_owner`. Another user's item answers 404, never 403.
- **Transactions:** services `flush()`; the caller commits once. Each tool call runs in its own savepoint.
- **Boundaries:** `app/modules` never imports FastAPI or `app/ai`. Nothing outside `app/ai/providers` depends on a provider's API.
- **Secrets:** environment variables only. Never in the database, a log, an error, a tool result or a test.
- **Content:** prompts, replies, tool arguments and tool results are not logged.
- **Providers:** no silent substitution of a provider or model. The user is told what failed.
- **Cost:** the worst case of a turn is priced before the first call, and usage is recorded per call as `provider` or `estimated`.
- **Prices:** model ids and prices live only in the pricing catalog.
- **Migrations:** never edit an applied revision. `0006` was reserved and never used; do not reuse it.
- **Sessions:** server-side sessions, CSRF tokens, the Origin allow-list and login limits are not weakened.

## Trade-offs

The reasoning behind older choices is only in the private archive repository. In exchange, a reader has one place to look and no contradictory rule sets.
