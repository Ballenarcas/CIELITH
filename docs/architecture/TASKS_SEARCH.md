# Tasks and Search

Backend: `app/modules/tasks` (`models`, `schemas`, `service`, `errors`) and `app/modules/search.py`. Routes: `app/api/v1/tasks.py`, `search.py`. Frontend: `src/features/tasks`, `src/features/search`, and the pages `TasksPage` and `OverviewPage`. Table: see [DATABASE.md](DATABASE.md).

All endpoints require a session; unsafe methods need `X-CSRF-Token`. Every query goes through `scope_to_owner`. A row owned by someone else answers 404 `not_found`.

## Tasks API

| Method | Path | Success | Notes |
|---|---|---|---|
| GET | `/api/v1/tasks` | 200 `Page[Task]` | Query below |
| POST | `/api/v1/tasks` | 201 `Task` | `title` required; `status` defaults to `todo`, `priority` to `medium` |
| GET | `/api/v1/tasks/{id}` | 200 `Task` | |
| PATCH | `/api/v1/tasks/{id}` | 200 `Task` | Partial; `null` clears `description` and `due_date` |
| DELETE | `/api/v1/tasks/{id}` | 204 | |

| Query param | Meaning |
|---|---|
| `status` | `todo`, `in_progress` or `done` |
| `open=true` | Everything that is not `done` |
| `due_from`, `due_to` | Inclusive `YYYY-MM-DD` bounds; undated tasks are excluded when either is set |
| `or_in_progress` | `true` adds to that range the tasks in progress, whatever their date: the list for today |
| `q` | Case-insensitive substring of the title |
| `limit` (default 50, max 100), `offset` | Pagination |

Order: open tasks first by due date (undated last), then priority (high first), then newest; done tasks follow, most recently completed first.

```json
{"id": "uuid", "title": "Pay rent", "description": null,
 "status": "todo", "priority": "high", "due_date": "2026-11-14", "completed_at": null,
 "created_at": "…Z", "updated_at": "…Z"}
```

Rules:
- `due_date` is a calendar day, not an instant. The server never decides what "today" is: the client computes today in the user's time zone (`user_settings.timezone`) and sends `due_from`/`due_to`. This keeps the backend free of a time-zone database dependency.
- `completed_at` is managed by the server: set when a task becomes `done`, cleared when it is reopened, untouched by other edits. Clients cannot send it.

## Search API

`GET /api/v1/search?q=` (1–120 characters) returns up to five tasks. Each hit has a `type`, so other kinds can be added:

```json
{"items": [{"type": "task", "id": "uuid", "title": "Buy garden hose", "detail": "todo"}]}
```

It uses the task list service, so ownership and matching rules are exactly those of the list.

## Frontend

| Route | What it does |
|---|---|
| `/` | Dashboard: tasks due today or overdue (with one-line capture) and the next 7 days |
| `/tasks` | Views Open / Today / Upcoming / Done (`?view=`), search (`?q=`), quick add, full editor dialog. `?new=1` opens the create dialog and `?task=<id>` opens a task, which is how search results link in |

- **Command palette**: Ctrl/Cmd+K or the top-bar button. Empty, it lists commands (create, go to); with text it also searches tasks. Arrow keys, Enter and Escape work.
- **Completing a task** updates every cached list optimistically and rolls back if the request fails.
- **Query keys**: `['tasks', …]`, `['search', term]`.
