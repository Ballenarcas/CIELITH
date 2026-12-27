# Database Design

PostgreSQL, accessed only by the backend through SQLAlchemy 2. Migrations live in `apps/backend/alembic/versions`. Constraint names follow a naming convention set on `Base.metadata`, so they are deterministic.

## Tables (revision `0001`)

### `users`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK, generated in the application (`uuid4`) |
| `email` | varchar(320) | unique; stored trimmed and lower-cased |
| `password_hash` | varchar(255) | Argon2id |
| `display_name` | varchar(100) | |
| `is_active` | boolean | default true |
| `created_at`, `updated_at` | timestamptz | |

### `user_settings`
One row per user (`user_id` is PK and FK to `users`, `ON DELETE CASCADE`). Columns: `timezone` (default `Europe/Madrid`), `locale` (default `es-ES`), timestamps and, since `0012`, `quiet_start` and `quiet_end`: local times in `timezone`, both null when quiet hours are off (`ck_user_settings_quiet_hours`: both or neither, and different). An end before the start is on the next day. Since `0033`, `event_notice_minutes` (default 15, null: no notices): how long before an event of the calendar the owner is told. Created with the user and lazily if missing. Add future per-user preferences here.

### `sessions`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, indexed |
| `token_hash` | varchar(64) | unique; SHA-256 hex of the cookie token |
| `csrf_token` | varchar(64) | per-session CSRF token |
| `created_at`, `last_seen_at` | timestamptz | |
| `expires_at` | timestamptz | absolute expiry; composite index `(user_id, expires_at)` |
| `revoked_at` | timestamptz, null | set on logout, by "Sign out my other devices" and by a change of password |

Defaults changed in revision `0002` from `UTC`/`en`. That revision only alters the column defaults for new rows; existing rows are never updated, so values a user already has are preserved (verified by an integration test on PostgreSQL).

### `tasks` (revision `0004`, without `project_id` since `0010`)
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, not null |
| `title` | varchar(200) | `ck_tasks_title_not_blank` |
| `description` | varchar(4000), null | |
| `status` | varchar(16) | default `todo`; `ck_tasks_status`: `todo`, `in_progress`, `done` |
| `priority` | varchar(8) | default `medium`; `ck_tasks_priority`: `low`, `medium`, `high` |
| `due_date` | date, null | a calendar day, not an instant |
| `completed_at` | timestamptz, null | `ck_tasks_completed_at`: set exactly when `status = 'done'` |
| `created_at`, `updated_at` | timestamptz | |

Index `ix_tasks_user_id_status_due_date (user_id, status, due_date)` serves the owner filter and the open-by-due-date views.

### `memories` (revision `0007`)
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, not null |
| `content` | text | `ck_memories_content_not_blank`; `ck_memories_content_length` caps it at 2000 characters |
| `pinned` | boolean | default true, false for the ones the assistant saves; pinned memories go with every message, the others when they are related to it |
| `created_at`, `updated_at` | timestamptz | index `(user_id, updated_at)` |

Revision `0007` revises `0005`.

### `assistant_actions` (revision `0008`)
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, not null, indexed |
| `conversation_id` | UUID | FK to `conversations`, `ON DELETE CASCADE`, not null: deleting a chat deletes its undo history |
| `message_id` | UUID, null | FK to `messages`, `ON DELETE SET NULL`; set when the reply is stored |
| `entity` | varchar(16) | check: `task`, `memory` and, since `0013`, `reminder` |
| `entity_id` | UUID | no FK: the item may be deleted |
| `operation` | varchar(16) | check: `create`, `update`, `delete` |
| `before`, `after` | JSON, null | snapshots of the item (null before a create / after a delete). Never returned by the API or logged |
| `created_at` | timestamptz | index `(conversation_id, created_at)` |
| `undone_at` | timestamptz, null | set by undo |

Revision `0008` revises `0007`. Revision `0009_action_memory_entity` revises `0008` and only widens `ck_assistant_actions_entity`; its downgrade deletes the `memory` rows first. Revision `0010_retire_projects_notes` drops `projects`, `notes` and `tasks.project_id`, and deletes the actions about them; downgrading brings the structure back, not the data. `0006` was never used; do not reuse the number.

### `conversations` (revision `0005`)
`id` UUID PK · `user_id` FK to `users` (`CASCADE`) · `title` varchar(200), not blank · `created_at`, `updated_at` timestamptz. `updated_at` is bumped when a message is added. Index `(user_id, updated_at)`.

### `messages` (revision `0005`)
| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `conversation_id` | UUID | FK to `conversations`, `ON DELETE CASCADE`; ownership is the conversation's |
| `role` | varchar(16) | `ck_messages_role`: `user`, `assistant` |
| `content` | text | |
| `status` | varchar(16) | default `completed`; `ck_messages_status`: `completed`, `truncated`, `interrupted`, `error` |
| `spoken` | boolean | since `0029`, default false: sent as it was heard, without anyone reading it, so its turn is marked as external content |
| `created_at` | timestamptz | index `(conversation_id, created_at)` |

**Order.** Within a conversation, `created_at` is strictly increasing. `add_message` (the only code
that stores a message) locks the conversation row (`SELECT … FOR UPDATE`), reads the latest
`created_at` of that conversation and stores `now`, or the latest value plus one microsecond when
the clock has not moved past it (two messages in one clock tick, or a clock that went back). Lock,
read and insert share the caller's transaction, so concurrent writers to one conversation
serialize under PostgreSQL's default `READ COMMITTED`. `conversations.updated_at` takes the same
value. Readers order by `created_at`, then `id`; the `id` tie-break only matters for rows written
before this rule, which are not modified. No schema change was needed. On SQLite (unit tests)
`FOR UPDATE` is a no-op and values come back without a time zone; they are read as UTC.

### `usage_records` (revision `0005`)
One row per provider call.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE` |
| `conversation_id`, `message_id` | UUID, null | FKs with `ON DELETE SET NULL`: spending survives deleting the conversation |
| `provider`, `model` | varchar | |
| `input_tokens`, `output_tokens` | integer | non-negative |
| `cache_read_tokens`, `cache_write_tokens` | integer | since `0022`, default 0: the parts of `input_tokens` read from and written to the provider's prompt cache |
| `usage_source` | varchar(16) | `provider` (reported) or `estimated` |
| `cost` | numeric(12,6) | estimated cost; `currency` is `EUR` |
| `pricing` | JSON | what `cost` was computed with; see below |
| `duration_ms` | integer | |
| `status` | varchar(16) | same values as `messages.status` |
| `background` | boolean | since `0017`, default false: spent without the owner asking, so it counts for the daily limit. Until the call ends its row holds the worst case, as `estimated` and `interrupted` |
| `created_at` | timestamptz | index `(user_id, created_at)` for monthly totals |

Token counts and cost live only here, not on messages.

`usage_records.pricing` keys (all strings unless noted):

| Key | Meaning |
|---|---|
| `version` | pricing catalog version |
| `input_per_mtok_usd`, `output_per_mtok_usd` | USD prices per million tokens |
| `per_minute_usd` | USD price per minute, instead of the prices per token, in a dictation |
| `cache_read_per_mtok_usd`, `cache_write_per_mtok_usd` | the same for cached input, or JSON null if the model has none. Missing in records older than `0022` |
| `usd_to_eur` | the effective rate `cost` used |
| `fx_source` | `environment`, `catalog` or `parity_fallback` |
| `fx_reference` | where the rate came from (text) |
| `fx_as_of` | date of the rate, or JSON null |
| `fx_estimated`, `fx_stale`, `fx_floor_applied` | JSON booleans |
| `fx_base_usd_to_eur` | the selected rate before the parity floor |
| `fx_margin` | margin applied once |

Records written before the FX resolver have only the first four keys; for them `usd_to_eur` is the rate used and the origin is unknown. No migration was needed: the column is JSON and nothing reads it back to recompute costs.

### `ai_settings` (revision `0005`)
One row per user (`user_id` is PK and FK, `CASCADE`), created lazily from the environment defaults: `provider`, `model`, `monthly_budget_eur` numeric(8,2) (> 0), `hard_limit_enabled` boolean (default true), `max_output_tokens` (256–32 000), timestamps. Since `0017`: `background_provider` and `background_model` (null: no background work), `background_daily_eur` numeric(6,2) (> 0, default 0.10), and `chat_reserved_eur` with `chat_reserved_until`, the worst case of the reply in progress. Since `0023`: `writer_provider` and `writer_model` (null: the background model also writes). Since `0025`: `reasoning_effort`, how much the chat model thinks (null: that model's default). Since `0028`: `dictation_enabled` boolean (default false). **API keys are never stored in the database.** `personality` text (since `0030`, default empty, 4,000 characters at most in the API) is how the owner wants the assistant to speak, and `pronunciation` text (since `0031`, default empty, 2,000 characters at most) how the voice says some words. Since `0032`: `talk_provider` and `talk_model`, which answer when the owner talks (null: the model of the chat). Since `0033`: `auto_draft` boolean (default false), whether a draft is written for each email that needs a reply.

### `events` (revision `0011`)
Something that happened, stored once however many times its source reports it.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, not null |
| `source` | varchar(64) | who reported it |
| `external_id` | varchar(255) | the source's own identifier, not blank. `uq_events_user_id`: unique with `user_id` and `source` |
| `kind` | varchar(64) | what happened |
| `payload` | JSON | untrusted data: never instructions, never logged |
| `created_at` | timestamptz | |

`record_event` stores the event and the job that handles it in the caller's transaction. The unique constraint decides between simultaneous deliveries; a repeat returns the stored event and creates nothing. Tested with 8 at once on PostgreSQL. Two sources so far: `calendar`, one for each event that is about to start, with its title and time (`ai/calendar_notices.py`; the identifier is a hash of both, so an event that is moved is announced again), and the simulator of the demo (`app/demo.py`).

### `jobs` (revision `0011`)
Background work, run by the `worker` process ([ADR 0004](../adr/0004-postgres-durable-queue.md)).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, not null, indexed |
| `event_id` | UUID, null | FK to `events`, `ON DELETE CASCADE`, indexed; null for work no event caused |
| `kind` | varchar(64) | which handler runs it |
| `payload` | JSON | the handler's input |
| `status` | varchar(16) | `pending`, `running`, `done`, `dead` (every attempt failed), `review` (unknown outcome, never retried automatically) |
| `run_at` | timestamptz | not before this time; index `(status, run_at)` |
| `urgent` | boolean | since `0012`, default false: an urgent job also runs during quiet hours |
| `lease_until` | timestamptz, null | `ck_jobs_lease`: set exactly while `status = 'running'` |
| `attempts`, `max_attempts` | integer | defaults 0 and 5. `attempts` grows with every claim and is never reset |
| `last_error` | text, null | the name of the error only: its message can quote the payload |
| `created_at`, `updated_at` | timestamptz | |

How a job runs (`modules/events/queue.py`, `app/worker.py`):

1. **Claim.** `FOR UPDATE SKIP LOCKED` takes the oldest due job, sets a 60-second lease, adds 1 to `attempts` and commits. A second thread renews the lease every 20 seconds.
2. **Quiet hours.** A due job that is not urgent is not claimed during its user's quiet hours: `run_at` moves to their end and no attempt is used. Changing the settings does not bring that time forward for jobs already moved.
3. **Complete.** The handler's changes and `status = 'done'` commit in one transaction, and only if `attempts` is still the claimed value. A worker that lost its lease therefore rolls back.
4. **Fail.** The changes are rolled back and the job waits about 30 s, 1 min, 2 min… (at most 1 hour, with jitter). After the last attempt it is `dead` and its user gets a notice, in the bell and on their devices.
5. **Crash.** The job stays `running` until its lease expires; then any worker claims it again. If that was its last attempt it becomes `dead`, also with a notice.

This covers changes in the database. An effect outside it could happen twice, which is what `review` is for; nothing sets that status yet because no handler has outside effects. Tested on PostgreSQL with four workers at once and with a process killed in the middle of a job.

```bash
docker compose exec backend python -m app.cli list-jobs        # dead or in review
docker compose exec backend python -m app.cli retry-job <id>   # five more attempts
```

### `reminders` (revision `0013`)
`id` UUID PK · `user_id` FK to `users` (`CASCADE`) · `text` varchar(200) · `remind_at` timestamptz, index `(user_id, remind_at)` · `notified_at` timestamptz, null while pending · `created_at`, `updated_at`.

Creating one also creates its job, `urgent` because the user chose the time: quiet hours do not move it. The job locks the reminder, sets `notified_at` and adds the notice in one transaction. It does nothing if the reminder was deleted or already delivered, so a deleted one needs no cleaning up and a restored one, which has two jobs, is delivered once.

### `mailboxes` and `emails` (revision `0016`)
The owner's inbox, read by the `mail` process ([ADR 0012](../adr/0012-email.md)). Both cascade with their user.

`mailboxes`: `account` (user name and server; unique per user) · `uid_validity`, `last_uid`: how far it has been read, null until the first connection · `checked_at`: the last check that worked · `last_error`: `auth`, `connection` or null · `send_from` (revision `0020`): the address replies leave from, null if sending is not set up; the mail process writes it · since `0024`, `import_days`: the older email the owner asked for ([ADR 0015](../adr/0015-import-older-email.md)), null once it is done, `import_count` and `import_capped`: how many the last import added and whether it stopped at the limit · since `0033`, `sorting_error` (`key`, `provider`, `budget`, `model` or null), `sorting_error_since` and `sorting_error_told`: why new email is not being sorted, since when, and whether the owner knows. Email that arrived since then is still sorted when it can be. The password is never stored.

`emails`: `mailbox_id`, `uid_validity`, `uid`: unique together, the server's own number for the message, because a sender could repeat a `Message-ID` to hide an email · `received_at`: when the server received it, index `(user_id, received_at)` · `from_name`, `from_address`, `reply_to`, `subject`, `message_id`, `reference_ids`: at most 1,000 characters each (4,000 for the references) · `text`: plain text, at most 20,000 characters, erased 30 days after it was stored · `truncated` · `attachments`: names only, at most 50 · `bulk`: a newsletter or automatic notice, by its headers. Since `0018`, what the model that read it said: `category` (`reply`, `info`, `noise` or `unsure`; null until then, and always for bulk mail), `urgent`, `summary` (at most 300 characters, as untrusted as the email) and `triage_attempts`, the calls that failed because of this email. Since `0024`, `imported`: it was in the inbox before the reading started. Since `0033`, `draft_tried`: CIELITH already tried to write its draft by itself, which it does once.

Each email is committed together with the new `last_uid`, so a crash neither loses nor repeats one. If the server renumbers the inbox (`UIDVALIDITY` changes), reading starts again after its newest message and a notice says so. Tested on PostgreSQL with four readers at once. An import does not move `last_uid`: it adds what is missing below it, one commit for each email, so one that is cut short goes on at the next check.

### `email_drafts` (revision `0019`)
The reply the owner is preparing, written by hand or by a model: at most one for each email. `id` UUID PK · `user_id` FK to `users` and `email_id` FK to `emails`, unique (both `CASCADE`) · `text`: plain text, at most 20,000 characters · `proposed` (revision `0033`): CIELITH wrote it before the owner asked, and they have not changed it · `updated_at`. It stays until it is sent, the owner deletes it or 30 days pass without a change.

### `email_draft_files` (revision `0021`)
The files the owner adds to a reply. `id` UUID PK · `user_id` FK to `users` and `email_id` FK to `emails` (both `CASCADE`, indexed) · `name`: cleaned, without folders, at most 150 characters · `size` in bytes · `sha256` · `content` · `created_at`. Deleted once the reply is sent, with the draft, or after 30 days.

### `email_replies` (revision `0020`)
The replies the owner approved, each with exactly what they saw. `id` UUID PK · `user_id` FK to `users` and `email_id` FK to `emails` (both `CASCADE`, indexed) · `sender`, `recipient`, `subject` · `text`: erased after 30 days, like that of an email · `files` (revision `0021`): the id, name, size and SHA-256 of each file, never its content · `args_hash`: the hash that was approved, the same as in the audit log · `message_id` · `status` and `error`, below · `created_at` · `updated_at`: when `status` changed.

| `status` | Meaning |
|---|---|
| `approved` | Waiting for the mail process. After 15 minutes it counts as `failed` (`expired`) and is never sent |
| `sending` | Written before the server is contacted, so nobody else can send it. After 10 minutes it counts as `review` |
| `sent` | The server accepted it. The draft is deleted |
| `failed` | It was certainly not sent: `auth`, `connection`, `rejected`, `expired`, or `files` if they are no longer those approved |
| `review` | Nobody knows. It is never sent again by itself |

After `failed` or `review` the draft is still there, and sending it needs a new approval.

### `notifications` (revision `0013`)
`id` UUID PK · `user_id` FK to `users` (`CASCADE`) · `kind` varchar(32): `reminder`, `event_soon`, `job_failed`, `mail`, `briefing`, `backup` or, in the demo, `simulated_event` · `text` varchar(500) · `link` varchar(100), null (revision `0033`): the page of CIELITH that it opens · `created_at` timestamptz, index `(user_id, created_at)` · `read_at` timestamptz, null while unread. Nothing deletes old ones.

### The daily briefing (revision `0027`)
Two columns of `user_settings`: `briefing_at`, a local time in `timezone` or null when it is off, and `briefing_next` timestamptz, when the next one is due. Saving a time plans one job, and that job plans the next day's in the same transaction as its notice. A job whose time is not `briefing_next` comes from an earlier setting and does nothing, so there is never more than one a day. After days without the server there is one, not one for each day. Code writes the notice, without a model: numbers, and the titles of up to three tasks in progress. An email counts if it arrived in the last day, needs a reply and has none sent from CIELITH.

### `push_devices` (revision `0026`)
The browsers that get notifications with the app closed ([ADR 0013](../adr/0013-installable-app.md)). `id` UUID PK · `user_id` FK to `users` (`CASCADE`), indexed · `session_id` FK to `sessions` (`SET NULL` since `0033`, `CASCADE` before), null, unique · `endpoint` varchar(2048), unique: the address at the push service · `p256dh` varchar(87) and `auth` varchar(22): what the browser gives to encrypt for it · `created_at` timestamptz. Signing out deletes the row, and so does a push service that says the device is gone. A session that only expires leaves it without one, so the device goes on getting notices until the owner signs in there again. "Sign out my other devices" and a change of password delete those too.

### `audit_log` (revision `0014`)
What the agent decided ([ADR 0006](../adr/0006-append-only-audit-log.md), [ADR 0011](../adr/0011-v0-3-scope.md)). Rows are only added: on PostgreSQL a trigger rejects `UPDATE`, `DELETE` and `TRUNCATE`.

| Column | Type | Notes |
|---|---|---|
| `seq` | integer | PK, the order of the chain |
| `user_id` | UUID | indexed; no foreign key, so deleting a user never touches the log |
| `actor` | varchar(16) | `assistant` or `owner` |
| `action` | varchar(64) | the tool name, or `undo` |
| `tier` | varchar(2), null | `L0`, `L1` or `L2`; null for what the owner does directly |
| `provenance` | varchar(32) | `owner`, or the external content the turn had read or heard: `calendar`, `email`, `voice`, or several joined with `+` (16 characters before `0029`) |
| `approval_id` | UUID, null | ties together the entries of one approval; no foreign key |
| `outcome` | varchar(16) | `executed`, `proposed`, `approved`, `denied`, `expired` (tried too late), `blocked` (the hash did not match), `failed` or `unknown` (a reply that may or may not have been sent) |
| `entity`, `entity_id` | varchar(16), UUID, null | what changed; no foreign key |
| `args_hash` | varchar(64), null | SHA-256, in canonical JSON, of the validated arguments that were sent. The arguments themselves are not kept, but a short one could be guessed by hashing candidates |
| `created_at` | timestamptz | |
| `prev_hash`, `hash` | varchar(64) | the previous entry's hash (64 zeros for the first) and SHA-256 of this entry's fields with it. `hash` is unique |

An entry is written in the same transaction as the change it records, so a change that is rolled back leaves no entry. On PostgreSQL a transaction-level advisory lock lets one writer chain at a time. Lookups and refused undos are not logged.

`docker compose exec backend python -m app.cli verify-audit` recomputes every hash. It says where the chain breaks, or prints the latest hash; keeping that hash elsewhere also reveals entries removed from the end.

### `approvals` (revision `0015`)
Changes the assistant asked for that run only if the owner approves them ([ADR 0005](../adr/0005-risk-tiers-and-approvals.md)).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | PK |
| `user_id` | UUID | FK to `users`, `ON DELETE CASCADE`, indexed |
| `conversation_id` | UUID | FK to `conversations`, `ON DELETE CASCADE`, indexed with `created_at` |
| `message_id` | UUID, null | the reply that asked; FK, `ON DELETE SET NULL` |
| `action_id` | UUID, null | the change it made, which can be undone; FK to `assistant_actions`, `ON DELETE SET NULL` |
| `tool`, `tier`, `provenance` | varchar | as in `audit_log` |
| `label` | text, null | the name of the item when it was asked; null for a new item |
| `args`, `args_hash` | JSON, varchar(64) | exactly what runs, and its hash |
| `status` | varchar(16) | `pending`, `approved`, `denied`, `expired` or `failed` (approved, but it no longer applied) |
| `created_at`, `expires_at`, `decided_at` | timestamptz | it expires 15 minutes after it is created |

A pending row past `expires_at` is shown as `expired`; the column changes only if someone tries to decide it. A row is decided once. `audit_log` keeps the decision when the conversation is deleted.

## Initial-user invariant

`create_initial_user` takes a transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock`) before counting users, so concurrent bootstraps run one at a time and all but the first are refused. A unique constraint was not used because "only one user" must not be baked into the schema once multi-user arrives. Tested with 8 simultaneous attempts (`tests/integration/test_postgres.py`).

## Ownership convention

Every future user-owned table gets `user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE` with an index, and all queries are restricted with `scope_to_owner`.

## Migrations

```bash
docker compose exec backend alembic upgrade head      # apply
docker compose exec backend alembic downgrade base    # roll back (drops every table)
docker compose exec backend alembic check             # models and migrations agree
```
