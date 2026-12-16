# Security policy

## Supported versions

Only the latest release receives fixes. CIELITH is in early development: do not expose it to the internet or connect it to accounts you cannot afford to lose.

## Reporting a vulnerability

Report it privately through GitHub: **Security → Report a vulnerability** in this repository. Please do not open a public issue.

Include the version or commit, the steps to reproduce it and what an attacker gains. Use synthetic data only.

## In scope

- An action that runs without the approval its risk tier requires.
- External content (email, calendar, webhook) that makes the agent act, or leaks data.
- Access to another account's data, or a way around sessions, CSRF protection or login limits.
- Secrets in logs, errors, API responses or the repository.

## Known limitations

The assistant currently applies changes without asking first, with undo as the only safeguard. [ADR 0005](docs/adr/0005-risk-tiers-and-approvals.md) replaces this in v0.3.0. The rest of the design is in [docs/architecture/SECURITY.md](docs/architecture/SECURITY.md).
