# Docker Deployment

`docker-compose.yml` is a **development** stack. For a server, see [Production](#production).

## Demo
`docker-compose.demo.yml` is a separate stack for evaluation: simulated model, synthetic data, port 5180 only, database in memory. It ignores `.env`. The backend refuses `DEMO_MODE` with `ENVIRONMENT=production` because the demo password is public. `app.cli simulate-event` sends it an invented event, which the worker turns into a notice; it also refuses to run without `DEMO_MODE`. `python infra/scripts/smoke_demo.py` checks a running demo.

## Services
| Service | Image | Notes |
|---|---|---|
| `database` | `postgres:17-alpine` | Named volume `postgres_data`; `pg_isready` health check; host port bound to 127.0.0.1 |
| `backend` | built from `infra/docker/backend.Dockerfile` | Python 3.12 + uv, runs as non-root, uvicorn with `--reload` added by the Compose file, waits for a healthy database |
| `worker` | same image as `backend` | `python -m app.worker`: runs background jobs. Gets no provider keys, and the link of the calendar if there is one. Does not reload: after a code change, `docker compose restart worker` |
| `mail` | same image as `backend` | `python -m app.mail_worker`: reads the owner's inbox. Only with `COMPOSE_PROFILES=mail`; the only one that gets the mailbox password. Does not reload either |
| `frontend` | built from `infra/docker/frontend.Dockerfile`, stage `dev` | Node 22 + pnpm, Vite dev server, proxies `/api` to `http://backend:8000` |

The base images are fixed by their digest, so the same commit always builds the same thing. Dependabot opens a pull request each month with the new ones.

They all share the `internal` network and use `restart: unless-stopped`. Published ports are bound to `127.0.0.1` only; PostgreSQL is never exposed publicly.

## Windows / Docker Desktop
Relative bind mounts and `127.0.0.1` port bindings are used so the stack works with Docker Desktop's Linux containers. If backend hot reload misses file changes from the Windows host, set `WATCHFILES_FORCE_POLLING=true` in the backend service environment; if frontend HMR misses changes, enable polling through Vite's `server.watch` options. Docker Desktop's file-event propagation can be unreliable for bind mounts.

## Persistence
Data lives in the `postgres_data` volume and survives `docker compose down` and restarts. Only `down -v` removes it.

PostgreSQL applies `POSTGRES_PASSWORD` only when it initializes an empty data directory. If you change the password in `.env` after the first start, update the role inside the container (or remove the volume with `docker compose down -v`, which deletes the data) before restarting the stack.

## Production
`docker-compose.prod.yml` is the production stack: images without source or reload, a static frontend that forwards `/api`, a copy of the database and the migrations before each start, another copy each day that is restored as a test, a role of the database that cannot change the audit log, no published port except one on `127.0.0.1`, and containers without privileges and with a read-only file system. It refuses to start without the exact images, which the release workflow fills in. [HOMELAB.md](HOMELAB.md) explains how to install it.
