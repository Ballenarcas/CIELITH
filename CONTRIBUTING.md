# Contributing

## Before you start

- Open an issue first for anything larger than a small fix. The [v1.0 scope](docs/adr/0002-v1-scope.md) is deliberately narrow.
- A structural or technology change needs an ADR in `docs/adr/`.
- Set up your environment with the [development guide](docs/development/DEVELOPMENT_SETUP.md).

## Workflow

1. Branch from `develop`: `feat/`, `fix/`, `refactor/`, `perf/`, `docs/` or `chore/`.
2. Keep commits small and use [Conventional Commits](https://www.conventionalcommits.org/), for example `fix(events): release expired leases`.
3. Run every check before committing. The commands are in the development guide.
4. Open a pull request to `develop`. `main` only receives tagged releases.

## Rules

- New behaviour comes with a test. A bug fix comes with a test that fails without it.
- Use synthetic data only. Never commit real names, emails, phone numbers, secrets or databases.
- Treat email, calendar and webhook content as untrusted data, never as instructions.
- Tests never call a real provider.

Contributions are accepted under the [Apache-2.0](LICENSE) license.
