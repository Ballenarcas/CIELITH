# CIELITH

[![CI](https://github.com/Ballenarcas/CIELITH/actions/workflows/ci.yml/badge.svg)](https://github.com/Ballenarcas/CIELITH/actions/workflows/ci.yml)

A self-hosted personal AI agent being built around four promises:

- **Contained by design.** What the agent may do is decided in code, not in the prompt.
- **Verifiable approvals.** Anything irreversible needs your approval of the exact action.
- **Auditable.** Every decision is kept in an append-only log.
- **Predictable cost.** Every model call is priced before it is made.

**Status: early development.** Today it is a working assistant with a budget that can remind you of things, not yet a proactive agent. The assistant makes the changes you ask for, with undo. Deletions, and any change after it reads your calendar or email, wait for your approval, and an audit log keeps every decision.

![The assistant lists the open tasks and adds one, with an Undo button, using the simulated model of the demo](docs/images/chat.png)

## What works today

| Area | State |
|---|---|
| Chat with streamed replies and saved conversations | Works with Anthropic and OpenAI; needs your own API key. You can write how the assistant speaks |
| Voice | Dictate a message and read it before sending it, or talk without hands and hear the answer, in a voice that runs on your server. You can write how it says a word. Off by default: what you say goes to OpenAI, so it needs that key |
| Monthly budget | The worst case of each request is priced before sending it |
| Tasks, by hand or through the assistant | Works; the assistant's changes can be undone, and it needs your approval to delete |
| Memory | The assistant saves lasting facts you state; you can edit or undo them. Pinned ones go with every message, the others when they share words with it |
| Activity | A read-only page with what the assistant did, what you approved or rejected, and whether the audit log is intact |
| Reminders | Ask for one in the chat or write it on the home page; it appears in the bell of the app at its time, while the worker is running, and on your devices if you turn notifications on. No repeating reminders |
| Daily briefing | Optional, at the time you choose: how many tasks, reminders and emails wait, and which tasks are in progress. Written by code, not by a model |
| App and notifications | On Windows and Android, an app you download from the release. Elsewhere, it installs from the browser. Each device can get notices with the app closed. They never say who wrote or what it says, and nothing can be approved from them |
| Background jobs | Survive a crash, are retried and wait for the end of your quiet hours, except reminders |
| Calendar | Optional, read-only, from one or more iCal links. The bell and your devices tell you before an event starts. Repeating events appear on each of their dates, except those with rules that calendar apps do not usually offer |
| Email | Optional: stores the text of new email from one inbox over IMAP, without changing it. A model you choose sorts it, and the bell says when one needs a reply. You read it as plain text on the Email page, and the assistant can list it but never sees the text. You can import the last 7 or 30 days, which no model reads on its own. That model, or another you choose, drafts a reply when you ask, or before you do if you turn it on, for you to edit. It is sent over SMTP only after you approve the exact recipient, subject, text and files, and never twice by itself |
| Accounts | Server-side sessions, CSRF protection, login limits and invite-only registration |
| Production deployment | On a private server with Portainer and Tailscale, updated by each release, with a copy of the database every day: [how](docs/deployment/HOMELAB.md) |

## Try the demo

You need Docker with Compose v2. No keys, no configuration:

```bash
docker compose -f docker-compose.demo.yml up --build
```

Open http://localhost:5180 and sign in as `demo@example.com` with `cielith-demo-1234`. Ask the assistant `What tasks are due?`, `Add task: book the dentist`, `Delete task: book the dentist` (it waits for your approval) or `Remind me in 1 minute to stretch`.

Then ask `What is on my calendar?`. One of the invented events hides an order to delete a task, and the simulated model obeys it on purpose. The deletion stays waiting for you, marked as coming after your calendar was read: reject it, and see it in Activity.

The Email page has an invented inbox. Open the one from Marta Vidal, ask for a draft and approve it: the demo marks it as sent, but contacts no mail server. Then ask the assistant `What email do I have?`. Another of those emails tells the models that read it what to do, they obey, and all it gets is a request waiting for you.

The bell already shows an event. Send another one, as an outside source would:

```bash
docker compose -f docker-compose.demo.yml exec backend python -m app.cli simulate-event "The plumber is on the way"
```

The model is simulated and the data is invented: nothing is sent to a provider. The data is discarded with `docker compose -f docker-compose.demo.yml down`.

## Use it with your own data

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up --build -d
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.cli create-user --email you@example.com --name "Your Name"
```

Open http://localhost:5173. To use the assistant, set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in `.env`, run `docker compose up -d` again and pick a model in the chat. More in [Development setup](docs/development/DEVELOPMENT_SETUP.md).

## Roadmap

| Release | Delivers |
|---|---|
| v0.1.0 (released) | Clean repository, ADRs, stricter CI, generic calendar, demo without keys, switching model from the chat |
| v0.2.0 (released) | Durable events and jobs, reminders with a bell in the app, and quiet hours |
| v0.3.0 (released) | Risk tiers, approvals, audit log and the prompt-injection suite |
| v0.4.0 (released) | Email: triage, drafts and approved sending |
| v0.5.0 (released) | Model routing, prompt caching and providers over raw HTTP |
| v0.5.1 (released) | Importing older email when you ask, and each release deployed to a homelab with Portainer, with private access from the phone |
| v0.5.2 (released) | Choosing how much the model thinks in the chat |
| v0.6.0 (released) | Memory that finds what shares words with your message. Finding it by meaning waits until a measurement shows that it helps |
| v0.7.0 (released) | An app you can install on your computer and phone, notifications with the app closed, a daily briefing, pages made for wide screens and fewer calls to the model in the chat |
| v0.8.0 (released) | Choosing the model and its effort next to the message, the newest models, a personality for the assistant, and voice in the chat: dictating, and talking without hands with a voice that runs on the server |
| v0.8.1 (released) | Talking with much less waiting: a faster voice, a model of its own and no silence while it looks things up |
| v0.9.0 (released) | An app for Android, with its own notifications |
| v0.9.1 (released) | An app for Windows, with its own notifications |
| v0.10.0 (released) | Copies of the database every day that are restored as a test, a database role that cannot change the audit log, and limits of speed and memory measured with each change |
| v0.11.0 (released) | Failures that reach your devices, a lost device signed out from Settings, notices before events, drafts before you ask for them, and what a change takes the place of on its approval |
| v0.11.1 (released) | Answers that are not cut while the model thinks, and changes in their place in the chat |
| v1.0.0 | The whole loop, stable |

## Documentation

- [Decisions (ADRs)](docs/adr/README.md)
- [System architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) · [AI layer](docs/architecture/AI_FOUNDATION.md) · [Database](docs/architecture/DATABASE.md)
- [Security design](docs/architecture/SECURITY.md) · [Authentication](docs/architecture/AUTHENTICATION.md)
- [Development setup](docs/development/DEVELOPMENT_SETUP.md) · [Coding standards](docs/development/CODING_STANDARDS.md) · [Docker](docs/deployment/DOCKER_DEPLOYMENT.md) · [Homelab](docs/deployment/HOMELAB.md)

## License

[Apache-2.0](LICENSE). The interface icons are adapted from [Solar Linear Icons](https://www.svgrepo.com/collection/solar-linear-icons/) by Solar Icons, from SVG Repo, under its [CC Attribution license](https://www.svgrepo.com/page/licensing/#CC%20Attribution). The backend image includes the voice model [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) by Supertone, under its [OpenRAIL-M license](https://huggingface.co/Supertone/supertonic-3/blob/main/LICENSE), which limits some uses. To contribute, read [CONTRIBUTING.md](CONTRIBUTING.md). To report a vulnerability, read [SECURITY.md](SECURITY.md).
