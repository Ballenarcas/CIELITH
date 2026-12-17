# 0004. Durable execution on PostgreSQL

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.2.0

## Context

Events must survive a crash, be retried safely and respect quiet hours. Today all work happens inside a request, and the request limiter and the one-turn-per-user guard live in memory.

## Options

1. Redis with Celery, RQ or similar: one more service to run and back up.
2. A workflow engine such as Temporal: strong guarantees, far too heavy for one user.
3. Tables in the PostgreSQL we already have, claimed with `FOR UPDATE SKIP LOCKED`.

## Decision

Option 3.

- **Deduplication:** an event has a unique `(source, external_id)` for each user. Receiving it twice creates it once.
- **Claims:** a worker takes a job under a lease and renews it. An expired lease makes the job available again.
- **Retries:** exponential backoff with jitter and a maximum; then the job is dead-lettered and visible.
- **Timers:** jobs with a future `run_at`. Quiet hours move `run_at`, in the user's time zone; urgent items are exempt.
- **Atomicity:** a job's result and the jobs it creates commit together.

## Trade-offs

Execution is at least once, so handlers must be idempotent. Exactly once is impossible for an external effect: if the process dies after SMTP accepted a message and before we recorded it, the outcome is unknown. Such a job goes to review and is never retried automatically.

Throughput is limited by PostgreSQL, which is far above what one person produces.
