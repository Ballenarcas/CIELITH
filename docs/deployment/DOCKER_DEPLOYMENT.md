# Docker Deployment

`docker-compose.yml` is a **development** stack. It is not yet production-ready.

## Demo
`docker-compose.demo.yml` is a separate stack for evaluation: simulated model, synthetic data, port 5180 only, database in memory. It ignores `.env`. The backend refuses `DEMO_MODE` with `ENVIRONMENT=production` because the demo password is public. `app.cli simulate-event` sends it an invented event, which the worker turns into a notice; it also refuses to run without `DEMO_MODE`. `python infra/scripts/smoke_demo.py` checks a running demo.

## Services
| Service | Image | Notes |
|---|---|---|
| `database` | `postgres:17-alpine` | Named volume `postgres_data`; `pg_isready` health check; host port bound to 127.0.0.1 |
| `backend` | built from `infra/docker/backend.Dockerfile` | Python 3.12 + uv, runs as non-root, uvicorn `--reload`, waits for a healthy database |
| `worker` | same image as `backend` | `python -m app.worker`: runs background jobs. Gets no provider keys. Does not reload: after a code change, `docker compose restart worker` |
| `mail` | same image as `backend` | `python -m app.mail_worker`: reads the owner's inbox. Only with `COMPOSE_PROFILES=mail`; the only one that gets the mailbox password. Does not reload either |
| `frontend` | built from `infra/docker/frontend.Dockerfile` | Node 22 + pnpm, Vite dev server, proxies `/api` to `http://backend:8000` |

They all share the `internal` network and use `restart: unless-stopped`. Published ports are bound to `127.0.0.1` only; PostgreSQL is never exposed publicly.

## Windows / Docker Desktop
Relative bind mounts and `127.0.0.1` port bindings are used so the stack works with Docker Desktop's Linux containers. If backend hot reload misses file changes from the Windows host, set `WATCHFILES_FORCE_POLLING=true` in the backend service environment; if frontend HMR misses changes, enable polling through Vite's `server.watch` options. Docker Desktop's file-event propagation can be unreliable for bind mounts.

## Persistence
Data lives in the `postgres_data` volume and survives `docker compose down` and restarts. Only `down -v` removes it.

PostgreSQL applies `POSTGRES_PASSWORD` only when it initializes an empty data directory. If you change the password in `.env` after the first start, update the role inside the container (or remove the volume with `docker compose down -v`, which deletes the data) before restarting the stack.

## Toward ZimaOS / Portainer (not done yet)
[ADR 0016](../adr/0016-homelab-deployment.md) decides how, for v0.6.0.

A production configuration still needs, and this repository does not yet provide:
- A production frontend image (static build served by a web server) and no `--reload` for the backend.
- A reverse proxy routing `/api` to the backend and everything else to the frontend (the app already uses relative API paths). Set `TRUSTED_PROXY_IPS` to the proxy's address first, or login rate limiting will treat all visitors as one client (see `docs/architecture/SECURITY.md`).
- Secrets supplied through Portainer's environment/stack settings, and `ENVIRONMENT=production` (disables API docs).
- Backups of the `postgres_data` volume.

The Compose file can be pasted into a Portainer stack once those pieces exist.
