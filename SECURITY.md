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

The assistant applies the changes you ask for, with undo. It needs your approval to delete anything, to send an email, and for any change after it reads your calendar or email ([ADR 0005](docs/adr/0005-risk-tiers-and-approvals.md)). The rest of the design is in [docs/architecture/SECURITY.md](docs/architecture/SECURITY.md).
