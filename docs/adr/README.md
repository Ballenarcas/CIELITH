# Architecture Decision Records

One file per decision: context, options, trade-offs, decision. An accepted ADR is not rewritten; a later ADR supersedes it and both link to each other.

"Accepted" means the direction is approved, not that the code exists. Each ADR says which release delivers it.

| ADR | Decision | Delivered in |
|---|---|---|
| [0001](0001-adopt-adrs.md) | Adopt ADRs; retire the previous decision log and guardrails | v0.1.0 |
| [0002](0002-v1-scope.md) | v1.0 is one end-to-end loop | v1.0.0 |
| [0003](0003-keep-python.md) | Keep Python for the backend | v0.1.0 |
| [0004](0004-postgres-durable-queue.md) | Durable execution on PostgreSQL | v0.2.0 |
| [0005](0005-risk-tiers-and-approvals.md) | Risk tiers, provenance and approvals | v0.3.0 |
| [0006](0006-append-only-audit-log.md) | Append-only, hash-chained audit log | v0.3.0 |
| [0007](0007-model-routing-and-budgets.md) | Model routing and autonomous budgets | v0.5.0 |
| [0008](0008-hybrid-memory.md) | Hybrid memory on PostgreSQL | v0.6.0 |
| [0009](0009-voice-adapter.md) | Voice behind an adapter | v0.8.0 |
| [0010](0010-raw-http-providers.md) | Replace provider SDKs with raw HTTP | v0.5.0 |
| [0011](0011-v0-3-scope.md) | What v0.3.0 delivers of 0005 and 0006: isolation in v0.4.0, the insert-only role in v0.9.0 | v0.3.0 |
| [0012](0012-email.md) | Email: IMAP and SMTP, a reader without tools, approved replies; the daily cap of 0007 moves here | v0.4.0 |
| [0013](0013-installable-app.md) | One installable web app for desktop and phone, with notifications; browser voice of 0009 moves to v0.8.0 | v0.7.0 |
| [0014](0014-models-chosen-by-role.md) | The owner chooses the model of each role | v0.5.0 |
| [0015](0015-import-older-email.md) | Import older email when the owner asks | v0.5.1 |
| [0016](0016-homelab-deployment.md) | Deploy each release to a homelab with Portainer, reached through Tailscale | v0.5.1 |
| [0017](0017-memory-by-meaning.md) | Memory by meaning, without a database extension | v0.6.0 (by words; by meaning, not measured yet) |
| [0018](0018-voice-in-the-chat.md) | Voice in the chat, without a realtime relay or phone calls | v0.8.0 |
| [0019](0019-voice-on-the-server.md) | Read the answers aloud with a voice that runs on the server | v0.8.0 |
| [0020](0020-app-for-windows-and-android.md) | An app for Windows and Android that shows the web app; production hardening moves to v0.10.0 | v0.9.0 (Android), v0.9.1 (Windows) |
| [0021](0021-production-hardening.md) | A database role for the application, daily copies that are restored as a test, and limits measured in CI | v0.10.0 |
| [0022](0022-work-ahead-and-problems.md) | Drafts before they are asked for, notices before events, and problems that reach the owner; webhooks wait until after v1.0 | v0.11.0 |
