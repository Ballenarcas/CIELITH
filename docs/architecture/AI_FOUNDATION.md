# AI Foundation

Persistent conversations, Anthropic and OpenAI behind one contract, streamed replies, per-user provider and model selection, estimated cost tracking with a monthly budget, and tools. Only models whose metadata has been verified can be selected or used: today that is four Anthropic and four OpenAI models, and the default is `gpt-6-luna`. The assistant can read and change the user's workspace; deletions, and changes made after reading the calendar, wait for the owner ([ADR 0005](../adr/0005-risk-tiers-and-approvals.md)).

## Layout

```
app/ai/
  providers/base.py                ChatProvider contract, events, ProviderError
  providers/transport.py           HTTP for the adapters: event stream, retries, timeouts, errors
  providers/anthropic_provider.py  Claude over HTTP (Messages API, streaming)
  providers/openai_provider.py     OpenAI over HTTP (Responses API, streaming)
  providers/registry.py            which providers have an API key
  pricing.json / pricing.py        model catalog, prices and `currency` block; cost calculation
  fx.py                            the one effective USD->EUR rate (pure, offline)
  models.py                        AiSettings, UsageRecord
  settings_service.py              per-user provider/model/budget/limits
  budget.py                        monthly aggregation, thresholds, pre-request check, daily background limit
  background.py                    calls to the models chosen for email: no tools, own daily limit when the owner is not present
  context.py                       system prompt and bounded history window
  orchestrator.py                  one chat turn: prepare, stream, run tools, persist, account
  tools.py                         lookups, the calendar, email and the write tools; validation; one commit per round
  actions.py                       assistant action log (`assistant_actions`), listing and undo
  dictation.py                     a recording turned into text for the message box
  speech.py                        a sentence read aloud with a voice that runs here
  approvals.py                     changes that wait for the owner: request, checks, refusal, listing
  activity.py                      the user's audit entries with the names of the items, for the Activity page
  verify_provider.py               operator-run check of catalog models (`verify-provider` CLI)
app/modules/conversations/         Conversation, Message, their schemas and CRUD service
app/api/v1/conversations.py        conversation CRUD and the streaming endpoint
app/api/v1/ai.py                   /ai/settings, /ai/transcriptions, /ai/speech, /ai/usage, /ai/actions and undo, /ai/approvals
```

Both providers are called over HTTP, without their SDKs ([ADR 0010](../adr/0010-raw-http-providers.md)), and only the two adapters know their APIs. Everything else uses the plain types in `base.py`, so the conversation code, persistence and frontend are identical for every provider. No LangChain or other orchestration framework is used. A turn is written as a small graph in plain Python: `TurnState` holds what the turn accumulates in memory, `_call_model` and `_run_tools` are its nodes, and `_next_tool_request` decides whether to run tools or finish (at most `MAX_TOOL_ROUNDS` rounds).

## Provider contract

`ChatProvider.stream(request)` is an async iterator that yields `TextDelta` events and then exactly one `Completed(stop_reason, usage)`, or raises `ProviderError`.

`ChatProvider.count_input_tokens(request)` returns the provider's own count of the input tokens that `stream(request)` would send: OpenAI's Responses input-token counter, Anthropic's `/v1/messages/count_tokens`. Both adapters build the model, instructions, messages and effort with the same function for counting and for generation, so the two cannot diverge. A failed request or a missing, zero or non-integer count raises `ProviderError`; there is no character-based or default count. Only `verify-provider` uses it today.

- `GenerationRequest`: model, system instructions, alternating messages, `max_output_tokens`, `timeout_seconds`, optional `temperature`.
- `Completed.stop_reason`: `end`, `max_tokens` or `refusal`. `usage` is what the provider reported, or `None`; adapters never invent counts.
- `ProviderError.kind`: `not_configured`, `auth`, `rate_limit`, `timeout`, `unavailable`, `invalid_request`, `unknown`. Its `message` is safe to show; the detail (an HTTP status or the name of an exception, never what the provider wrote) goes only to the server log.
- `generate(provider, request)` collects a stream into a full response for callers that do not stream.

Provider specifics:

| | Anthropic | OpenAI |
|---|---|---|
| API | `POST /v1/messages` with `stream: true` | `POST /v1/responses` with `stream: true` |
| System prompt | `system` | `instructions`; a `developer` message at the start of `input` when caching |
| Prompt cache (chat only) | `cache_control` on the system prompt, on the whole request and, when related memories follow it, on the user's message, 5 minutes | `prompt_cache_options.mode: implicit` and a breakpoint after the system prompt and, when related memories follow it, after the user's message, 30 minutes. Otherwise `explicit` without breakpoints, because OpenAI caches, and charges for it, by default |
| Output limit | `max_tokens` | `max_output_tokens` |
| Reasoning | Model default (adaptive). The request's effort (in the chat, the one the owner chose; otherwise the model's catalog `default_reasoning_effort`) is sent as `output_config.effort`, never as a top-level `reasoning`; nothing is sent when it is null. The catalog validates it against the model's own list. No environment variable sets or replaces it | The same effort is sent as `reasoning.effort` (`gpt-6-luna`: `medium` by default); nothing is sent when it is null |
| Temperature | Never sent (current Claude models reject sampling parameters) | Sent only if `AI_TEMPERATURE` is set and the catalog entry has `supports_temperature: true` |
| Retention | Provider default | `store: false` |
| Usage | `input_tokens` + `cache_creation_input_tokens` + `cache_read_input_tokens`, and `output_tokens`, from `message_start`, replaced by the totals in `message_delta` | `input_tokens` (cached ones included), `input_tokens_details` and `output_tokens` from the completed event |

**Connection** (`transport.py`): 10 seconds to connect, the request's `timeout_seconds` for each read and twice that for the whole call, retries included. In the chat it is 10 minutes (`CHAT_TIMEOUT_SECONDS`), because a model that thinks a lot can send nothing for minutes and the owner can stop it; in the rest it is `AI_REQUEST_TIMEOUT_SECONDS`. A call is sent again once, and only if no answer had started: after a connection error, a timeout, or a 408, 409, 429 or 5xx status, unless `x-should-retry` says otherwise. `Retry-After` is respected up to 2 minutes. Redirects are not followed. Anthropic can also report an error in the middle of a reply; its type decides the `ProviderError.kind`, and it is not retried.

Reasoning tokens are billed as output tokens by both providers and count against the output limit.

There is **no automatic fallback**, neither between providers nor between models. If the selected provider fails, the user is told why. (Anthropic's optional server-side refusal fallback is deliberately not enabled: it would switch model, and price, without the user choosing it.)

## Configuration

API keys are read from the server environment only. They are never stored in the database, returned by any endpoint, sent to the browser, or logged (`repr=False` on the settings fields). The settings API reports only whether each provider is configured.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | empty | Provider credentials. A provider without a key cannot be selected or used |
| `AI_DEFAULT_PROVIDER` | `openai` | Provider for a user who has not chosen yet. It must have a verified model, or the backend refuses to start |
| `AI_ANTHROPIC_MODEL` | `claude-opus-5-6` | Default Anthropic model. Must be in the catalog and verified when Anthropic is the default provider; otherwise tolerated (Anthropic then has no default) |
| `AI_OPENAI_MODEL` | `gpt-6-luna` | Default OpenAI model. Must be in the catalog and verified while OpenAI is the default provider, or the backend refuses to start |
| `AI_MAX_OUTPUT_TOKENS` | `4096` | Default output limit per reply (256–32 000) |
| `AI_REQUEST_TIMEOUT_SECONDS` | `120` | How long to wait for the provider each time it is silent, except in the chat, which waits 10 minutes. A whole call can take twice that |
| `AI_TEMPERATURE` | unset | See the table above |
| `AI_CONTEXT_MAX_CHARS` | `24000` | Memories (at most a quarter) plus history sent with each request |
| `AI_REQUESTS_PER_MINUTE` | `20` | Per-user request throttle |
| `AI_MONTHLY_BUDGET_EUR` | `10` | Initial monthly budget (1–500) |
| `AI_WARNING_THRESHOLDS` | `50,80,100` | Warning levels, in percent of the budget |
| `AI_PRICING_FILE` | unset | Path to a replacement pricing catalog |
| `AI_USD_TO_EUR` | unset | Manual USD→EUR rate (0.5–2.0); overrides the catalog's `currency` block |
| `AI_USD_TO_EUR_AS_OF` | unset | Date (`YYYY-MM-DD`) of the reference rate in `AI_USD_TO_EUR`; requires it |
| `AI_FX_MARGIN` | unset | Conservative margin (0–0.5); overrides the catalog's `conservative_margin` |
| `AI_FX_MAX_AGE_DAYS` | `30` | A dated rate older than this (1–365) is an estimate |

The environment gives defaults. The user's own choice (provider, model, budget, spending cap, output limit) is stored in `ai_settings` and edited on the Settings page. The provider and model can also be changed from the chat header, which lists only usable models with their price. Either way the change applies to the whole account, from the next message.

### Models and pricing

`app/ai/pricing.json` lists the models with their prices (USD per million tokens), limits, reasoning-effort vocabulary and verification metadata, plus a `currency` block (the manual USD→EUR rate) and a `version`. A model that is not in the catalog cannot be selected, because it could not be costed; being in the catalog is not enough (see below). Model ids appear only there and in the two default settings above.

### Verification and availability

Each model records two separate things in `verification`:

- `metadata`: ids, prices, limits and effort vocabulary were checked against the provider's official documentation (`last_checked_on`, `source`). **This decides whether the model can be used.**
- `live_access`: a real call with the owner's API key has succeeded. Today every model is `unverified`; `metadata` never implies it. The API reports it as the warning `live_access_unverified`, and Settings says "Access with your API key has not been tested yet".

Rules:

- **V10**: a model is available only when its metadata is verified AND its provider has an API key. `unavailable_reason` is `metadata_unverified` (checked first) or `provider_not_configured`.
- **V11**: a provider with `auto_routing: false` has no model with `auto_routable: true`. Both are false everywhere: there is no automatic routing.
- **V12**: the default model is the configured one only if it is in the catalog and verified; otherwise there is none. Nothing ever falls back to another model.
- **V13**: `AI_DEFAULT_PROVIDER` must have a verified model and its configured model must be verified, or the backend refuses to start with a message naming the variable. An unverified `AI_ANTHROPIC_MODEL` is tolerated while Anthropic is not the default.
- **V14**: an unverified model may have unknown (null) limits and efforts.
- **V1–V9** are the integrity rules: unique model ids per provider (V1); verified metadata has `last_checked_on` and an `https://` `source` (V3, V8); `live_access: verified` only with verified metadata (V4); `max_output_tokens` within the context window (V6); no duplicate efforts in a model's own list, which is that model's whole vocabulary (V7); a `YYYY-MM-DD` catalog `version` (V9). Completeness of limits and efforts for verified models is still not enforced.

The catalog validator runs on every construction of the catalog (load, startup, tests). It also rejects the legacy `usd_to_eur` key. Two rules need more than the file and run only at startup: every catalog provider has a registered adapter (V2) and no `last_checked_on` is in the future (V5); a failure stops the backend with `Invalid AI pricing catalog: …`.

**In the API.** Each model in `GET`/`PATCH /ai/settings` has `available`, `unavailable_reason`, `warnings`, `verification` (`metadata`, `live_access`, `last_checked_on`), prices and capabilities. For an unverified model the prices (`input_per_mtok_usd`, `output_per_mtok_usd`, now `number | null`) and capabilities (`context_window_tokens`, `max_output_tokens`, `reasoning_efforts`, `default_reasoning_effort`) are JSON `null`: never zero, never omitted. The catalog keeps the internal prices, and costs and usage snapshots always use them. Each provider has `available` (an API key and at least one verified model) and `default_model` (null when its configured model is unknown or unverified).

**Changing the selection** (`PATCH /ai/settings` with `provider` and/or `model`): a provider switch without a model uses that provider's configured model, never a substitute. Checks run in this order, the first failure wins, and nothing is written: 422 `unknown_model` → 422 `model_not_verified` → 409 `provider_not_configured`. An unverified model therefore gives `model_not_verified`, with or without a key. A change that touches only the budget or limits always works.

`reasoning_effort` is the owner's choice for the chat, null for the model's default. One that the resulting model does not list gives 422 `unsupported_effort`; changing to a model without the stored one returns it to null. Background work ignores it.

**Stored selections** are never migrated or replaced. A selection saved before its model became unverified stays as it is: Settings and the chat explain it, the composer is disabled and the chat refuses with `model_not_verified` until the user chooses another model. New users get `AI_DEFAULT_PROVIDER` and its verified default.

**To update prices or add a model**: edit the file (or point `AI_PRICING_FILE` at your own copy), bump `version`, and restart the backend. No code change is needed. Every usage record stores the prices and exchange rate that were used, so older costs remain explainable after an update.

### Exchange rate (USD → EUR)

Prices are in USD; budgets are in EUR. `app/ai/fx.py` turns the configuration into **one effective rate** per request, and that single rate is used for the pre-request reservation, the budget check, the stored cost and the figure shown in Settings. Nothing calls an exchange-rate service: the rate is manual and dated.

The catalog block (shipped values):

```json
"currency": {
  "base_usd_to_eur": 1.0,
  "as_of": null,
  "reference": "parity fallback: no verified reference rate configured",
  "conservative_margin": 0.05
}
```

How the rate is resolved:

1. **Source**: `AI_USD_TO_EUR` if set (`source: environment`), else `currency.base_usd_to_eur` if not null (`catalog`), else parity 1.0 (`parity_fallback`).
2. **Date**: only the selected source's date counts (`AI_USD_TO_EUR_AS_OF` or `currency.as_of`). The other source's date never changes the result.
3. **Estimate**: the rate is `estimated` when it is the parity fallback, has no date, or is older than `AI_FX_MAX_AGE_DAYS` (`stale`; exactly that many days is still fresh). "Today" is the UTC date.
4. **Parity floor**: an estimated rate is never taken below 1.0.
5. **Margin**: `AI_FX_MARGIN` if set, else `currency.conservative_margin`, always applied once: effective rate = base (floored if estimated) × (1 + margin), as an exact `Decimal`.

With the shipped catalog and no environment rate, the effective rate is 1.05 (undated catalog rate, so an estimate). To get a closer figure, set `AI_USD_TO_EUR` and `AI_USD_TO_EUR_AS_OF` from a reference you trust, or edit the catalog block, and refresh it within `AI_FX_MAX_AGE_DAYS`.

**Validation.** Rates must be 0.5–2.0 EUR per USD, margins 0–0.5, the maximum age 1–365 days; a date cannot be in the future, and a date without its rate is rejected. Every value is checked, including the source that is not selected, and an invalid value is an error, never corrected or replaced by another source. The backend checks the catalog and these settings at startup and refuses to start with a message naming the variable or catalog key. A stale or undated rate is not an error. A catalog that still has the old top-level `usd_to_eur` key is rejected with an explicit message: replace it with a `currency` block.

**In the API.** `GET`/`PATCH /ai/settings` return `usd_to_eur` (the effective rate, the only rate published) and an `fx` object that explains it: `source`, `reference`, `as_of`, `estimated`, `stale`, `margin`, `max_age_days`. `GET /ai/usage` and the budget summary in the chat stream include `fx_estimated`, which describes the current rate used for new costs and for the cap check; past records keep their own rate. The Settings page shows the rate, its origin and, when it is an estimate, why.

Shipped catalog (2026-12-25), prices in USD per million input / cache read / cache write / output tokens, all with metadata verified against the providers' documentation and live access unverified:

| Anthropic | Price | OpenAI | Price |
|---|---|---|---|
| `claude-fable-5-2` | $8 / $0.20 / $10 / $40 | `gpt-6.3-astra` | $8 / $0.40 / $10 / $40 |
| `claude-opus-5-6`, `claude-opus-5-5` | $4 / $0.20 / $5 / $20 | `gpt-6.2-sol` | $2 / $0.10 / $2.50 / $10 |
| `claude-sonnet-5-6`, `claude-sonnet-5-5` | $2 / $0.10 / $2.50 / $10 | `gpt-6.1-terra` | $1 / $0.05 / $1.25 / $5 |
| `claude-haiku-5-5` | $0.10 / $0.01 / $0.125 / $0.50 | `gpt-6-luna` | $0.10 / $0.01 / $0.125 / $0.50 |

`cache_read_per_mtok` and `cache_write_per_mtok` are optional, but always together. The chat only caches with a model that has them.

Context is 1,000,000 tokens (Anthropic) or 1,050,000 (OpenAI) and output 128,000. The levels of `gpt-6.2-sol` come from the list of models, because its own page only says that it rejects `none`. Claude Opus 5.6 needs an Anthropic account with 30-day data retention, the standard one; otherwise its requests fail. The 5.6 models reject a request whose instructions, tools or earlier messages changed after they produced a thinking block: a turn builds them once, and thinking never leaves its turn. `long_context_threshold_tokens` is metadata only: above it OpenAI (272,000) and Claude Haiku 5.5 (100,000; the other Claude models have one price) charge more, and those prices are not modelled. The default context stays far below both; with `AI_CONTEXT_MAX_CHARS` near its maximum, Haiku's cost could be underestimated. Re-check the sources before relying on any of them.

### Live verification (`verify-provider`)

How an operator checks that the catalog models really answer. Run it from `apps/backend`:

```bash
uv run python -m app.cli verify-provider                       # simulation: nothing is sent
uv run python -m app.cli verify-provider --model gpt-6-luna --execute
uv run python -m app.cli verify-provider --execute --yes --max-cost-eur 0.05
```

- **Simulation** (default): no provider is contacted, not even to count tokens. For each model it shows the output estimate (the probe's output limit × catalog price × effective rate) and the input as "not calculated without network"; it shows no total.
- **`--execute`**: per model, the provider counts the input of a fixed, short probe; the estimate (input + the probe's output limit, at catalog prices and the effective rate) and the total are shown; then one confirmation (type `verify`) authorises one minimal generation per model. Without a terminal it refuses unless `--yes` is given, and `--yes` requires `--max-cost-eur`. Above that amount nothing is generated.
- A model without a price or an output limit, with unverified metadata, whose provider has no key or no counter, or whose count fails gets no generation and is reported as `estimate_unavailable` or `refused`. An invalid catalog or exchange-rate configuration stops the run before any call.
- No retries (`max_retries=0`), so each model costs at most one count and one generation request. It refuses to run with `--execute` when `CI`, `GITHUB_ACTIONS` or `PYTEST_CURRENT_TEST` is set; tests use fake providers.
- Models default to the provider's verified models (`--provider` defaults to `AI_DEFAULT_PROVIDER`); `--model` (repeatable) narrows the list.
- The JSON report goes to `~/cielith-verify/` by default and is refused inside the repository. It holds the status, counted tokens, output limit, estimates, exchange rate and its condition, reported usage and normalized errors. It never holds keys, headers, the probe or the reply.
- The estimate is not an invoice, a quote or a billing cap. Nothing is written to the catalog, the database or the provider configuration: recording `live_access: verified` stays a separate, reviewed change.
- Exit codes: `0` every model passed (or simulated), `1` at least one did not, `2` invalid options or a refused run.

### Voice

Dictating and talking in the chat ([ADR 0018](../adr/0018-voice-in-the-chat.md)). Both are off until the owner turns them on (`dictation_enabled`), because the recording goes to OpenAI, whatever model answers.

- **Model**: the `transcription` block of a provider in the catalog, with its price per minute and the same `verification`. `dictation_available` in `/ai/settings` says whether the server has the key. Without one the request gives 409 `provider_not_configured`; nothing else is tried.
- **Audio**: the browser converts what it recorded to plain samples (one channel, 16 kHz, 16 bits), so their number is the duration. The limit (120 seconds, 413 `recording_too_long`) and the cost depend on it and not on what the browser says.
- **Cost**: checked against the monthly budget and recorded before the call, as `estimated`, because OpenAI does not report the duration it charged. A call that fails is removed again, except after a timeout, which may have been charged.
- **Dictating**: the text returns to the message box and nothing else happens. The owner reads it and sends it, so it is a message like any other and does not mark the turn.
- **Talking** (`features/chat/talk.ts`): the browser decides by loudness when somebody starts and stops speaking (0.9 seconds of silence), and sends it with `spoken: true`. What was said is turned into text after 0.4 seconds of silence, while the pause goes on, in up to three pieces and a last one, so the text is usually ready when the pause ends. A spoken turn uses `talk_model` if the owner chose one, or the model of the chat, always with the lowest effort that the model offers. The turn starts with the provenance `voice`, so every change waits for the owner on the screen. The mark is stored in `messages.spoken`: asking again, or writing after a spoken message that got no answer, keeps it. A note that goes with the message, and not in the system prompt, asks for a short answer without Markdown, and for a few words before looking something up: the end of that text is sent before the tools run, so it is heard while they do.
- **Reading aloud** (`app/ai/speech.py`, `features/chat/speech.ts`): `POST /ai/speech` turns a sentence of up to 600 characters into a WAV file with a voice that runs on this server ([ADR 0019](../adr/0019-voice-on-the-server.md)). The browser asks for the next sentence while the one before is heard. The silence that the voice leaves around each sentence is cut. One is made at a time. A language that the voice does not know is read without its rules. Without the model (`SPEECH_MODEL_DIR`, which the Docker image brings) it gives 503 `voice_unavailable` and the answer is only written. Speaking over it needs to be louder than its own echo; touching the screen always stops it.
- **Pronunciation** (`ai_settings.pronunciation`): one word a line, `word = sound`. It replaces whole words in what the voice receives, and a sound written in Japanese is said apart and in Japanese.
- **Talking ends** by itself after a minute without speech, after 15 minutes in all, or when the page is not on the screen. These limits are in the browser; the monthly budget and the request limit are on the server.
- Neither the audio nor the text is stored or logged.

### Adding another provider

1. Write `app/ai/providers/<name>_provider.py` implementing `ChatProvider.stream` and `count_input_tokens`, and mapping its errors to `ProviderError`.
2. Add its API-key setting to `core/config.py` and one entry to `ProviderRegistry._factories`.
3. Add a `providers.<name>` block to the pricing catalog.

Nothing else changes: persistence, orchestration, the API and the frontend are provider-agnostic.

## Memory

The user manages memories in `/memory` (`/api/v1/memories`) or saves a chat message with "Save to memory". On every turn `prepare_turn` reads the user's pinned memories, most recently updated first, drops duplicates that differ only in case or whitespace, and keeps those that fit in `AI_CONTEXT_MAX_CHARS // 4` (a memory that does not fit is skipped). They are listed in the system prompt as information about the user, not instructions. Of the ones that are not pinned, up to 8 that share a word with the user's last message go with that message, in what is left of the same share ([ADR 0017](../adr/0017-memory-by-meaning.md)); the history gets the remaining characters. They count in the estimated input, so the budget check covers them. The model can also read all memories with `list_memories` and save or edit one with `create_memory` / `update_memory` when the user states something durable in their own message; new ones are not pinned, each write is an undoable action (`entity: memory`), and it cannot delete, pin or unpin.

## Tools

**Related memories** (`matching_memories`): both texts are split into words and reduced to their root with PostgreSQL's Spanish and English dictionaries, common words are dropped, and rare words count more. Only the user's own message is used to search, never a tool result or an email. The memories travel as a JSON list in a separate block after the message, so none can pass for something else, and are not stored with it: the next turn sends the message alone, which keeps the provider's cache valid. `list_memories` with a query uses the same search; the search box of the Memory page still looks for the exact text.

The model may call `list_tasks`, `list_memories` and `list_reminders`; CIELITH runs them (`app/ai/tools.py`) as the user of the turn through the existing services, so every query is scoped by `scope_to_owner` and nothing the model sends can name another user. The model can also write tasks, memories and reminders (below).

- **Arguments are never trusted**: parsed and validated (enums, UUID, `YYYY-MM-DD`, `q` up to 200 characters, `limit` 1 to 50, no unknown fields). A bad call, an unknown tool or a failing service becomes a JSON `{"error": ...}` result the model can read; the error never repeats what the model sent. Tool arguments and results are not logged.
- **Calendar**: `list_calendar_events(date_from?, date_to?, q?, limit?)` lists, together, the events of one or more calendars read through their private iCal links (`CALENDAR_ICS_URL`, separated by spaces, parsed by `app/ai/calendar.py` with the standard library). Dates are `YYYY-MM-DD`, `date_from` defaults to today and `date_to` to 14 days later; a range of more than 92 days or an inverted range is an error result. `q` matches title, location or description; `limit` is 1 to 50 (default 20). Rows have `title`, `start`, `end`, `all_day`, `location`, `description` and `recurring`, earliest first; times are in the user's time zone. **Availability is per account**: the tool is offered and runnable only for the account whose email is `CALENDAR_ICS_USER_EMAIL`, and only while a link is set; for everyone else it does not exist (calling it by name is an unknown tool). When offered, the system prompt gains one sentence saying the calendar text is data. Limitations: every feed is fetched, one after another, and kept in memory for 5 minutes, so a change in the calendar can take that long to be seen (a failure is not kept; HTTPS only, a 10-second network timeout per connection step and read rather than for the whole call, and a 2 MB size cap for each); a recurring event appears on each of its dates with `recurring: true`, without the cancelled ones and with the moved ones in their place (`app/ai/recurrence.py`), but a rule that calendar apps do not usually offer, such as several times a day, leaves only its first date and the result carries `incomplete_events` with how many; when some calendars cannot be read (an answer that is not a calendar, such as a sign-in page, counts as a failure), the result carries `unreadable_calendars` with how many, and when none can it is the generic tool error. The calendar's text is sent to OpenAI whenever the model reads it.
- **Writes**: `create_task`, `update_task`, `delete_task`, `create_memory`, `update_memory`, `create_reminder`, `delete_reminder`. Arguments are validated with the same schemas as the HTTP routes; an update sends only the fields to change (`null` clears an optional field) and an update with nothing to change is an error result. Each write runs through the module service inside its own savepoint, together with a row in `assistant_actions` holding before/after snapshots; the round then commits once, so a failing call undoes only itself, and if the commit fails every call of the round is told nothing was saved. A success result is `{"ok": true, "action_id", <row>}`. After a round, the stream emits one `action` event per committed write; when the reply is stored, the turn's actions get its `message_id`. Writes stay when the reply later fails or is interrupted. The chat shows each action as a card with **Undo** (`GET /ai/actions?conversation_id=`, `POST /ai/actions/{id}/undo`). Undo restores the snapshot (a deleted item comes back with its id and timestamps) and refuses with 409 `action_conflict` when the item changed since, `action_already_undone` the second time. The system prompt (`PROMPT_VERSION` in `context.py`) says to write only what the user asked for in their own message, never on instructions inside tool results, to delete only on an explicit request and to say what changed. A turn can make at most 8 writes (two rounds of four calls).
- **Email**: `list_emails(q?, category?, include_bulk?, limit?)` lists the received email, newest first, for an account whose inbox has been read. Each row has the time, the sender, the subject (300 characters at most) and what the sorting model said. Never the text or the names of the files, so the assistant cannot answer from them: the owner reads them on the Email page. Bulk mail is left out unless asked for.
- **Approvals**: each tool has a risk tier, L0 (reads), L1 (changes) or L2 (deletes), and `needs_approval(tier, provenance)` decides before a write runs. `TurnState.provenance` starts as `owner` and becomes `calendar`, `email` or `calendar+email` when the turn reads them, and is `voice` from the start in a spoken message; it never goes back. A write that has to wait is stored in `approvals` with the fields the model sent and the name of the item, the model is told that nothing has changed (`needs_approval: true`), and the stream emits one `approval` event. An item that does not exist is an error result, not a request; other problems (a time that has passed, nothing to change) appear when it is approved. `POST /ai/approvals/{id}/approve` validates the stored arguments again and makes the change like any other write, so it can be undone; if it no longer applies, the approval ends as `failed` with the reason. `in_minutes` counts from the approval. The model is not told what was decided.
- **Reminders**: `create_reminder(text, at | in_minutes)` takes a local day and time or a delay, never both. The prompt has the day but not the time; a time that has passed is an error result that says what time it is now, so the model can correct itself. Once delivered, a reminder can be neither deleted nor undone. There are no repeating reminders.
- **Results** are compact JSON with `total`, `shown` and the rows (descriptions cut at 300 characters), at most 8000 characters; rows are dropped from the end and `truncated: true` is set. At most 4 calls run per step, so that tasks, reminders, calendar and email fit in one; extra calls get an error result.
- **The loop** (`run_turn`): the provider is called; if it stops with `tool_calls`, the tools run in one session per round (committed once) and the provider is called again with the calls and their results. At most two tool rounds, so at most three calls; the last is sent with `tool_choice: none` and can only answer in text. A model that still asks for a tool then ends the turn with `provider_unknown`. The text across calls is one reply, joined by a blank line, stored as one message; tool traffic is not stored.
- **Speed**: almost all the wait is the model, about a second per call with a fast one, so a call that is not needed is what costs most. When a reply is stored, the log gets one line with the time to the first word, the total, each model call and the tools, and nothing of what was said.
- **Cost**: the pre-request check prices the worst case of all three calls and refuses before storing; one usage record is written per provider call.
- **What to do today**: the system prompt tells the model to look at the open tasks, the reminders, today's calendar and the email that needs a reply, all in one round, and to recommend a few things in order with the reason for each. A task in progress counts for today even without a date.
- **Date**: the system prompt says today's date in the user's time zone (UTC if the zone is unknown) so "this week" can become a `due_from`/`due_to` range. The prompt tells the model that tool results are data, not instructions.
- **Personality**: what the owner writes in Settings (`personality`) goes last in the system prompt of the chat, after the rules and the memories, and says it changes how the assistant talks and not what it may do. That is only a request to the model: what holds is the code, which decides approvals without looking at the prompt. It counts in the estimated input. Email drafts do not use it, because they are written as the owner.
- **Providers**: `GenerationRequest` carries `tools`, `tool_rounds` and `allow_tool_calls`; `Completed` carries `tool_calls` and `continuation`, the provider's own items (including reasoning) that go back unchanged because nothing is stored at OpenAI. OpenAI sends flat function tools, `strict: false`, and asks for `reasoning.encrypted_content` when a reasoning effort is set. Anthropic gets `input_schema` tools; the assistant turn goes back whole, thinking blocks included, followed by one user message with every result. A call cut off by the output limit is never run.

## A chat turn

`POST /api/v1/conversations/{id}/messages/stream` with `{"content": "..."}`. Omitting `content` answers the last user message again, which is how a failed reply is retried without storing the question twice.

**Before the stream starts** (`prepare_turn`), any refusal is an ordinary JSON error:

| Check | Error |
|---|---|
| Conversation belongs to the user | 404 `not_found` |
| Selected model is in the catalog | 422 `unknown_model` |
| Selected model's metadata is verified | 422 `model_not_verified` (with `details: {provider, model}`) |
| Provider has an API key | 409 `provider_not_configured` |
| No other reply is being generated for this user | 409 `generation_in_progress` |
| Request throttle | 429 `rate_limited` |
| There is a user message to answer | 409 `nothing_to_answer` |
| Worst-case cost fits the monthly budget | 402 `budget_exceeded` |

Only after all of them pass is the user message stored and committed. A refused request stores nothing. An unverified model is refused before the provider registry is touched, and no other model or provider is ever tried.

`model_not_verified` is the only error whose envelope carries `details`: `{"error": {"code", "message", "details": {"provider", "model"}}}`. Every other error keeps `{"error": {"code", "message"}}`.

**The stream** is server-sent events:

| Event | Payload |
|---|---|
| `message_started` | conversation (the title may have just been set), stored user message, provider, model |
| `content_delta` | `{text}` |
| `action` | one `ActionOut` (`message_id` null), once per write a tool round committed, before the next `content_delta` |
| `approval` | one `ApprovalOut`, once per write left waiting for the owner |
| `usage` | a usage record, once per provider call that was recorded |
| `message_completed` | stored assistant message, `truncated`, budget summary |
| `error` | `code`, `message`, `retryable`, the partial message if one was stored, budget summary |

A stream always ends with `message_completed` or `error`. A stream that ends with neither was cut, and the client reports it as interrupted.

**How a reply is stored** (`messages.status`):

| Outcome | Status | Final event |
|---|---|---|
| Finished normally | `completed` | `message_completed` |
| Hit the output limit | `truncated` | `message_completed` with `truncated: true` |
| Provider failed midway, or the model refused | `error` | `error` |
| Client disconnected or pressed Stop | `interrupted` | none (the connection is gone) |

Only `completed` and `truncated` replies are sent back to the model on later turns.

The database is not held open while the model generates: the request session commits before the stream, and the final write uses a short session of its own (`get_session_opener`).

## Budget and cost

All figures are in EUR and are **estimates built from CIELITH's own usage records**.

- **Cost of a call** = (plain input tokens × input price + cache reads × read price + cache writes × write price + output tokens × output price) ÷ 1 000 000 × the effective USD→EUR rate, rounded half-up to 6 decimals once, at the end.
- **Explainable**: each usage record stores the catalog version, the USD prices and the rate it used (see [DATABASE.md](DATABASE.md)).
- **Usage source**: `provider` when the provider reported the counts; `estimated` when it did not (a cancelled or broken stream), using about 3 characters per token. Estimated spend is shown separately.
- **Nothing is recorded** when the provider was never reached or failed before producing output. After a timeout the worst case is, because the provider may charge what the model thought.
- **Monthly total**: the sum of usage records since the first day of the month, in UTC. Usage survives deleting its conversation.
- **Warnings** at 50 %, 80 % and 100 % (configurable) appear in the chat and on the Settings page.
- **Prompt cache**: the chat re-sends the same instructions, tools and earlier messages in every call, so the provider keeps them and charges later reads far less. A write costs 25 % more than plain input, so a message sent after the cache has expired costs slightly more than without it. Email calls and `verify-provider` do not use it: their prompts are not repeated.
- **Pre-request check**: the worst case (estimated input, at the cache-write price when the chat caches, plus the full output limit) must fit in what is left of the budget. If not, the request is refused with an explanation and nothing is sent.
- **Two processes, one budget**: the row of `ai_settings` is locked during the check, and the worst case of a reply stays reserved there until its real cost is recorded. A reply that is lost stops being reserved after the longest that a turn can take: twice the request timeout for each of its three calls, plus a minute.
- **Background work** (`app/ai/background.py`, [ADR 0012](../adr/0012-email.md)): calls that nobody is waiting for use a model of their own, never have tools and have a daily limit (€0.10, by UTC day) that turning off the spending cap does not lift. The worst case is recorded as spent before the call and corrected afterwards, so a process that dies, or a call that times out, counts as the most it could have cost. The model and the limit are chosen in Settings (`background_provider` and `background_model`, sent together, both null to turn it off; `background_daily_eur`, 0.01 to 5), with the same checks as the model of the chat. Sorting email and the drafts that the owner did not ask for are the uses today; the drafts can reach only half of the limit, so there is always something left for sorting. A second model (`writer_provider` and `writer_model`, both null for the same one, [ADR 0014](../adr/0014-models-chosen-by-role.md)) writes the drafts the owner asks for, which count for the month but not for the daily limit, and looks again at the email the first could not sort, which does count for it.
- **Spending cap**: on by default. The user can raise the budget or turn the cap off; with the cap off nothing is blocked, and spending is still shown. The cap is never bypassed silently.

### Sorting email

`app/ai/mail_triage.py` runs in the `mail` process after each check of the inbox. It takes the email of the last 2 days that is not bulk (of what the owner imported, only what was received in them), newest first, and asks the background model about each one, once.

- **What is sent**: the sender, the subject, the number of attached files and the first 6,000 characters of the text. Never tasks, memories or the names of the files.
- **What comes back**: exactly `category` (`reply`, `info`, `noise` or `unsure`), `urgent` and `summary`. Anything else is stored as `unsure`, never guessed. The answer can use 1,500 tokens, at low effort if the model has levels.
- **What it causes**: only `reply` does something, a job that adds a notice to the bell. The job waits for the end of the quiet hours even if the email is urgent, because a stranger wrote the text that says so. The notice has our words, the sender and the subject, not the summary.
- **Second look**: once the rest is sorted, each email the model answered as `unsure`, or whose answer was not valid, goes once to the model that writes, if the owner chose a different one. It gets the same text. Only a valid answer that is not `unsure` replaces the first; over a limit or if the call fails, the email stays `unsure`.
- **When it fails**: over a limit, or if the provider is down, the rest waits for the next check, however long it takes: the 2 days count from when it stopped working. The Email page says why. The owner is told once, in the bell and on their devices: at once if the key was rejected or the model is not available, and after an hour if it may pass by itself. An email whose call fails by itself 3 times becomes `unsure`, so it cannot stop the others. Each of those calls may cost its worst case.

A long email costs at most about €0.001 with `claude-haiku-5-5`, so the default limit is enough for about 90 of them a day.

### Drafting a reply

`app/ai/mail_writer.py` runs when the owner asks for a draft on the Email page. If they turned it on in Settings (`auto_draft`, [ADR 0022](../adr/0022-work-ahead-and-problems.md)), it also runs after sorting, once for each email of the last 2 days that needs a reply and has no draft, files or reply.

- **What is sent**: that email (sender, subject, the stored text and the number of files), the owner's name and their instructions, to the model chosen to write, or the one that sorts if there is no other. Never tasks, memories, other email or the names of the files.
- **Kept apart**: the instructions go in the system prompt and the email is the only message, so a stranger's text is never next to them. The model has no tools, so one that is deceived can only write a bad draft.
- **What comes back**: plain text, cleaned like a received email and stored in `email_drafts` in place of the previous draft. If the call fails, is refused or does not fit in 4,000 tokens, the previous draft stays (`draft_failed`).
- **Limits**: the rate limit of the chat and the monthly budget; for those nobody asked for, half of the daily limit.

The owner can also write or edit the draft by hand, without any model.

**This is not a guaranteed financial cap.** Provider billing can lag, round differently, change price, or include usage made outside CIELITH with the same key. A reply already in progress can also finish slightly over the limit. Set a spending limit in each provider's console as the real backstop.

With the defaults, a typical turn on `gpt-6-luna` (about 3 000 input and 1 000 output tokens) costs roughly €0.0008, so €10 is on the order of 12 000 turns a month. `gpt-6.1-terra` is about 10 times more expensive and `gpt-6.3-astra` about 80 times; both can be selected in Settings.

## Security

- Every conversation and AI endpoint requires a session; unsafe methods need the CSRF token and pass the Origin check. All queries go through `scope_to_owner`; messages are reached only through an owned conversation.
- The model's tools are the task lookup, the optional reads of the calendar and the stored email, the task and reminder write tools and the memory read/create/update tools (an injected memory would persist into later turns until undone), all run as the user of the turn; it has no other database access, no filesystem or shell, and no network access except the calendar link. Calendar and email can carry instructions, so once either is read every change in that turn waits for the owner, whatever the model does. What remains is in [SECURITY.md](SECURITY.md).
- Replies are rendered as Markdown with `react-markdown`, which does not interpret raw HTML and strips unsafe link protocols.
- Limits: 16 000 characters per message, a bounded context window, a configurable output limit, one generation at a time per user, and a per-minute throttle.
- Prompts and replies are not logged. Provider errors are logged by class name only.

## Known limitations

- No global search tool, no memory extraction outside the chat turn, no attachments or image input. Later turns see the final text, not what a tool returned. Automated tests prove the tool protocol only against synthetic answers, and `verify-provider` sends no tools. Related memories are found only by words they share with the message, not by meaning, and every pinned memory is paid for on every turn.
- The throttle and the one-at-a-time guard are in memory, so they assume a single backend process (like the login limiter).
- Prompt caching was checked by hand with `claude-haiku-5-5` and `gpt-6-luna` on 2026-12-24; the automated tests use synthetic answers. It cannot help below the provider's minimum prompt (512 tokens at Anthropic, 1,024 at OpenAI). Once a conversation is long enough to lose its oldest messages, only the instructions and tools are read from the cache. Cached tokens are stored but not shown in the interface.
- The context window is cut by characters, not by exact token counts, and older messages are dropped rather than summarized.
- Only the newest 100 messages of a conversation are shown.
- Message order (shown and sent to the model) relies on strictly increasing `created_at` per conversation (see [DATABASE.md](DATABASE.md)); it can run a few microseconds ahead of the wall clock after a tie or a clock step back.
- The budget month uses UTC, not the user's time zone.
- The USD→EUR rate is manual: it is only as fresh as the value the owner sets, and is marked as an estimate when undated or stale.
- Not verified against the real APIs: all tests use fake providers and synthetic answers, by design. Model metadata is verified only against documentation (`live_access: unverified`), and the explicit `reasoning.effort` is proven only with synthetic answers. `verify-provider` exists, but has not been run with a real key; whether the token counters accept each catalog model is therefore unverified.

## Next

See the [ADRs](../adr/README.md) and the roadmap in the [README](../../README.md#roadmap).
