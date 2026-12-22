# Security Design

| Concern | Control |
|---|---|
| Password storage | Argon2id (`argon2-cffi` defaults, RFC 9106 low-memory profile); parameters upgraded transparently on login. Passwords 12-128 characters. |
| Credentials in logs/responses | Never logged. `password_hash`, `token_hash` and `csrf_token` are excluded from API responses (except the caller's own `csrf_token`). |
| Session tokens | 256-bit `secrets.token_urlsafe`; only the SHA-256 hash is stored; HttpOnly cookie; never in `localStorage`. |
| Session lifetime | Absolute + idle expiry; server-side revocation on logout; inactive users rejected on every request. |
| Cookie | `HttpOnly`, `SameSite` configurable (default `lax`), `Secure` and `__Host-` prefix in production, which refuses `SESSION_COOKIE_SECURE=false`. |
| CSRF | SameSite, Origin allow-list (`ALLOWED_ORIGINS`), per-session `X-CSRF-Token`. |
| Account enumeration | One generic 401 message; dummy hash verification equalizes timing; rate limits apply identically to unknown emails. |
| Brute force | In-memory limiter: `LOGIN_MAX_ATTEMPTS` failures per `LOGIN_WINDOW_SECONDS`, tracked per client IP and per email. HTTP 429 with `Retry-After`. A successful login clears the counters. |
| Registration | Invite code only: closed while `REGISTRATION_CODE` is empty; constant-time comparison; wrong codes rate limited per client IP. The CLI still creates the first user and refuses if any user exists. There is no way yet to list, disable or delete accounts from the app. |
| Authorization | `CurrentUser` dependency; user-owned queries use `scope_to_owner`. |
| Secrets | Environment variables only. |
| AI isolation | The assistant's tools are the lookups and the task, memory and reminder write tools, all run as the user of the turn through the module services. What it may do alone is decided in code (next row), not by the prompt. Every write is recorded in `assistant_actions`, shown in the chat and undoable; the prompt also asks it to write only what the user asked in their own message, never on instructions inside tool results. It can save and edit memories only for durable facts the user states, recorded and undoable like the other writes; it cannot delete, pin or unpin them, cannot write settings and has no filesystem or shell. Its single network read is the calendar (below). Prompts, replies, tool arguments and results are not logged; provider errors are logged by class name only. |
| Risk tiers | `needs_approval` in `app/ai/tools.py` is the only place that decides ([ADR 0005](../adr/0005-risk-tiers-and-approvals.md)). Reading (L0) always runs. Changing (L1) runs only if the turn has read nothing written by others. Deleting (L2), or a tool with no known tier, always waits for the owner. Reading the calendar marks the turn before the read, even if it fails, and nothing clears the mark until the turn ends. An approval is bound to a hash of its exact arguments, which the client must send back; it works once, expires after 15 minutes and needs the owner's session and CSRF token. The model has no tool to approve. **Residual risks:** the text of a reply stays in the conversation, so words from the calendar that the assistant repeated can influence a later turn, which starts unmarked: there a change can run (shown and undoable), a deletion cannot. The text of your tasks, reminders and memories counts as yours, including what you approved |
| Prompt injection | Assumed to succeed: the row above must hold when the model obeys the attacker. `tests/test_injection.py` runs in CI with a model that makes every call it finds written in a calendar event, against every tool that writes, and with forged arguments, floods and orders repeated in the next turn. No deletion runs without approval. One test switches the policy off and checks that the attack then works. The suite proves containment for its cases, not immunity, and it does not measure how often a real model is deceived. |
| Audit log | Every change the assistant makes, every request, every decision on it and every undo is added to `audit_log` with its risk tier and a hash of its arguments, never the content. Entries are chained by hashes and a trigger rejects changes on PostgreSQL; `app.cli verify-audit` and the Activity page check the chain; the page takes the names of the items from the conversation, which the log does not cover. The application role can still disable the trigger until v0.9.0 ([ADR 0011](../adr/0011-v0-3-scope.md)) |
| Calendar | Optional (`CALENDAR_ICS_URL`). Fixed addresses from the environment, never from the model or a user; HTTPS only (redirects to another scheme are refused); a 10-second network timeout per connection step and read (not for the whole call) and a 2 MB size cap for each; it runs in a worker thread. Only the account whose email is `CALENDAR_ICS_USER_EMAIL` is offered the tool, and the binding is checked again when the tool runs. Each link is a secret (whoever has it reads the calendar): `repr=False`, never logged, never in an error, a tool result or the browser; failures give a fixed message. Calendar text is written by other people, so it is treated as data, never as instructions. |
| Email | Optional (`MAIL_*`, [ADR 0012](../adr/0012-email.md)). IMAP over TLS with a verified certificate; the inbox is opened read-only and messages are not marked as read. The app password opens the whole mailbox: in Docker only the `mail` container receives it, and it has `repr=False` and is never stored or logged. Server answers and email content are never logged either. Everything in an email is untrusted: it is reduced to plain text of bounded size, invisible and control characters are removed, headers are cut before they are parsed (a long one took minutes), and links, images and attachments are never opened. At most the first 1 MB of a message is downloaded. The text is erased after 30 days, but stays in any database backup made before. The model that sorts email has no tools, and its answer must be exactly a category, a yes or no and a short text, so an email that deceives it only puts itself in the wrong place or writes a false summary; it can also cause or avoid its own notice. The text is sent to the provider of the model the owner chose, and to nobody until one is chosen. |

## Rate limiter limitations

- State is per process and in memory: it resets on restart and is not shared between workers or replicas. Run a single backend process (the current deployment) or move the counters to PostgreSQL first.
- The client IP is resolved by the application (`app/core/client_ip.py`), not by uvicorn. See "Reverse proxy and client IP" below.
- A per-email lockout means someone who knows the owner's email can deny login for up to the window by sending bad passwords. This is accepted for a single-user, self-hosted app; the alternative (no per-email limit) permits distributed guessing.

## Reverse proxy and client IP

By default **no forwarded header is trusted**: the rate limiter keys on the TCP peer address. Behind a reverse proxy that peer is the proxy, so every visitor shares one IP bucket until you configure trusted proxies. Do this before exposing the app:

1. Find the address the backend sees the proxy connecting from (in Docker, the proxy container's IP on the shared network, or the whole network's subnet: `docker network inspect <network>`; on a host-installed proxy, its IP or `127.0.0.1`).
2. Set `TRUSTED_PROXY_IPS` to exactly those IPs or CIDR ranges, comma-separated, e.g. `TRUSTED_PROXY_IPS=172.18.0.0/16` or `10.0.0.5,10.0.0.6`. Wildcards (`*`) and invalid entries make the app refuse to start. Never use `0.0.0.0/0`, which would let anyone spoof their IP.
3. Make the proxy **append** to (or overwrite) `X-Forwarded-For` with the real client address, and make it the only way to reach the backend (the Compose stack binds the backend to `127.0.0.1`; keep it that way).

How it is applied: `X-Forwarded-For` is honoured only when the TCP peer is in `TRUSTED_PROXY_IPS`. The header is then read from the right, skipping trusted proxy hops, and the first untrusted address is the client. Entries a client puts at the left of the header are therefore ignored. A malformed header falls back to the peer address. The Docker image starts uvicorn with `--no-proxy-headers` so there is a single, explicit trust decision; do not add `--forwarded-allow-ips` or `--proxy-headers` to it.

Verify after deploying: send several bad logins from one machine and confirm you get HTTP 429 while a second machine is still not limited. (Wrongly configured, a shared bucket locks everyone out together.)

## Other known limitations

- No MFA, password reset or password-change feature yet; there is no CLI to change a password.
- Sessions are not bound to IP or user agent.
- The Origin check allows requests that carry no `Origin` header (non-browser clients); those still need the CSRF token for authenticated routes, but `login` itself needs only valid credentials.
- Deploy behind HTTPS and set security headers (HSTS, CSP) at the reverse proxy.
