# 0016. Deploy each release to a homelab with Portainer

- **Status:** accepted, 2026-12-24
- **Delivered in:** v0.5.1
- **Amended by:** [0021](0021-production-hardening.md) (scheduled copies, restore tests, the insert-only role and benchmarks arrive in v0.10.0)
- **Amends:** [0013](0013-installable-app.md) (private HTTPS access moves from v0.7.0 to v0.5.1, and deployment from v0.9.0)

## Context

CIELITH only runs as a development stack on the owner's computer: it stops when the computer does, and each update is done by hand. The owner has a homelab with Portainer and wants each release to reach it alone. The repository is public and the homelab holds private data.

## Options

1. GitHub Actions calls a Portainer webhook. Portainer must then be reachable from the internet.
2. A GitHub runner inside the homelab. In a public repository, someone else's pull request could run code next to the data.
3. The homelab pulls: CI publishes images and Portainer watches the repository.

## Decision

Option 3. Nothing in the homelab is opened to the internet, and GitHub keeps no credential for it.

- **What starts it:** a version tag, which only the owner publishes. That is the approval. Pushes to `develop` or `main` deploy nothing.
- **Images:** after the tests pass, CI builds the backend and the frontend and publishes them to GitHub's registry with the token of the workflow, for Intel and AMD processors only. They contain no secrets and no `.env`.
- **Order:** CI moves a `deploy` branch to the release only once its images are published. Portainer polls that branch, so it never sees a version without images.
- **Production stack:** its own Compose file with the images fixed to that version. No source mounted, no reload, a static frontend that also forwards `/api`, and only named volumes.
- **Migrations:** one container saves a copy of the database and then runs them. The rest starts only if both work.
- **Secrets** are typed by the owner in Portainer and stay there.
- **HTTPS** is needed to sign in, because production refuses a session cookie without it. Tailscale Serve gives it, with its own certificate, to the devices of the owner's private network, the phone included. Tailscale Funnel, which would publish it to the internet, is not used.

Scheduled backups, restore tests, the insert-only role of [0011](0011-v0-3-scope.md) and benchmarks stay in v0.9.0.

## Trade-offs

- If a migration fails, CIELITH stays stopped until the owner acts. That is better than running on a half-changed database.
- Going back to an older version means restoring the copy made before the update: migrations are not undone alone.
- A new release takes some minutes to arrive, because Portainer polls.
- Portainer, Tailscale and GitHub's registry become part of what the owner has to trust.
- The name of the machine in the Tailscale network appears in the public list of certificates. Nobody outside can reach it, but it should not say anything private.
- The copy is kept on the same machine. It protects from a bad update, not from a broken disk.
- Moving from the computer needs a dump and restore, and only one of the two may read the mailbox.
