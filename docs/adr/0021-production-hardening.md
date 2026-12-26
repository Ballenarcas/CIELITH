# 0021. A role for the application, daily copies and measured limits

- **Status:** accepted, 2026-12-26
- **Delivered in:** v0.10.0
- **Amends:** [0003](0003-keep-python.md) (when to revisit Python), [0011](0011-v0-3-scope.md) (the insert-only role arrives here), [0016](0016-homelab-deployment.md) (scheduled copies, restore tests and benchmarks arrive here)

## Context

Three promises were left for production. The application connects with the role that owns the tables, so whoever controls it can turn off the trigger that protects the audit log. The database is only copied before an update, and nobody knows whether a copy can be restored until it is needed. And [0003](0003-keep-python.md) set limits that were never measured in Docker.

A server that already runs updates itself, with nobody watching, so none of this may stop it.

## Options

**The password of the new role**

1. A new variable that is required. Every server that updates itself would stop until its owner adds it.
2. One that the server makes and keeps in a volume. Nothing to type, but a secret would live in a file, and until now they only live in environment variables.
3. A new variable that is optional. Without it, everything works as before and the log says what is missing.

**The daily copy**

1. A job of the worker. The worker would need the PostgreSQL programs and the password of the owner of the tables.
2. A container of its own, with the PostgreSQL image that is already used.

## Decision

Option 3 and option 2.

- **Role:** `cielith_app` reads and writes rows, and owns nothing. In `audit_log` it can only read and add; it cannot change tables, roles or the version of the schema. After each migration, `app.cli protect-database` creates it or updates what it may do. With `POSTGRES_APP_PASSWORD`, the backend, the worker and the mail process get only that password; the one of the owner stays in the containers that copy and migrate.
- **Daily copy:** the `daily-backup` container saves one each day and restores it in a database of its own, which it then drops. Only a copy that was restored counts. There are seven, one for each day of the week, and each takes the place of the one from the week before. If one fails, the bell says so once, it tries again every hour and the container is shown as unhealthy.
- **Where:** in a volume, or in the folder of `CIELITH_BACKUPS`, which can be on another disk. The copies from before each update go there too, and are not deleted.
- **Limits:** `infra/scripts/benchmark.py` fills the demo with years of invented data and measures it. CI runs it with each change and fails over 250 MB of resident memory without the voice, 300 ms for a page or 500 ms from a message to the first words, without counting the model. The limit of [0003](0003-keep-python.md) for the voice relay no longer applies: [0018](0018-voice-in-the-chat.md) left it without one.

## Trade-offs

- Until the owner adds the variable, the audit log is protected as before: by the trigger and the chain of hashes.
- The password that owns the tables is still on the server, in the containers that copy and migrate. The role protects from the application, not from whoever controls the server.
- After restoring a copy, the migration container has to run again to give the role its permissions.
- The notice of a copy that failed is written to the database by the container itself, outside the application.
- The copies are not encrypted, and by default they are on the same disk as the database.
- The restore test needs room for a second copy of the database for a moment.
