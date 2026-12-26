"""Measure the backend with years of invented data. For the demo stack only (ADR 0021):

    AI_REQUESTS_PER_MINUTE=1000 docker compose -f docker-compose.demo.yml up --build -d --wait
    docker compose -f docker-compose.demo.yml exec -T backend python - < infra/scripts/benchmark.py

It runs in the container of the backend, so the times are those of the server alone: without the
network, the web server or a real model. It fails if a limit is passed.
"""

import http.cookiejar
import json
import math
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

from app.core.config import get_settings
from app.core.time import utcnow
from app.database.session import get_engine
from app.demo import DEMO_EMAIL, DEMO_PASSWORD
from app.modules.conversations.models import Conversation, Message
from app.modules.mail.models import Email, Mailbox
from app.modules.memories.models import Memory
from app.modules.tasks.models import Task
from app.modules.users.models import User
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
MEMORY_MB = 250  # ADR 0003
READ_MS = 300  # what still feels immediate
CHAT_MS = 500  # what the server adds to the wait for the model
WORDS = "garden invoice dentist train school insurance window recipe museum battery".split()  # noqa: SIM905


def words(number: int, count: int) -> str:
    return " ".join(WORDS[(number * 7 + i * (number % 9 + 1)) % len(WORDS)] for i in range(count))


def fill() -> None:
    now = utcnow()
    with Session(get_engine()) as db:
        user = db.scalars(select(User.id).where(User.email == DEMO_EMAIL)).one()
        mailbox = db.scalars(select(Mailbox.id).where(Mailbox.user_id == user)).one()
        ago = [{"created_at": now - timedelta(hours=i)} for i in range(5000)]
        tasks = [
            {
                "user_id": user,
                "title": f"{words(i, 4)} {i}",
                "status": "done" if i % 10 else "todo",
                "completed_at": now if i % 10 else None,
            }
            for i in range(5000)
        ]
        db.execute(insert(Task), [a | b for a, b in zip(tasks, ago, strict=True)])
        memories = [
            {"user_id": user, "content": f"{words(i, 15)} {i}", "pinned": False}
            for i in range(2000)
        ]
        db.execute(insert(Memory), memories)
        emails = [
            {
                "user_id": user,
                "mailbox_id": mailbox,
                "uid_validity": 1,
                "uid": 1_000_000 + i,
                "received_at": now - timedelta(hours=i + 1),
                "from_name": f"Sender {i % 50}",
                "from_address": f"sender{i % 50}@example.net",
                "subject": words(i, 6),
                "message_id": f"<{i}@example.net>",
                "reference_ids": "",
                "text": words(i, 400),
                "truncated": False,
                "attachments": [],
                "bulk": False,
                "category": "info",
                "summary": words(i, 12),
            }
            for i in range(5000)
        ]
        db.execute(insert(Email), emails)
        for number in range(300):
            chat = Conversation(user_id=user, title=words(number, 4))
            db.add(chat)
            db.flush()
            lines = [
                {
                    "conversation_id": chat.id,
                    "role": ("user", "assistant")[i % 2],
                    "content": words(number + i, 60),
                    "created_at": now - timedelta(minutes=99 - i),
                }
                for i in range(20)
            ]
            db.execute(insert(Message), lines)
        db.commit()


opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
headers = {
    "Content-Type": "application/json",
    "Origin": get_settings().allowed_origins.split(",")[0],
}


def call(method: str, path: str, body: object = None) -> bytes:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"{BASE}/api/v1{path}", data, headers, method=method)
    with opener.open(request, timeout=60) as response:
        return bytes(response.read())


def resident_mb() -> float | None:
    status = Path("/proc/1/status")
    if not status.exists():
        return None  # not in the container
    line = next(line for line in status.read_text().splitlines() if line.startswith("VmRSS"))
    return int(line.split()[1]) / 1024


def timed(work: Callable[[], object]) -> float:
    started = time.perf_counter()
    work()
    return (time.perf_counter() - started) * 1000


def percentiles(measure: Callable[[], float], times: int) -> tuple[float, float]:
    measure()  # the first one also opens connections
    taken = sorted(measure() for _ in range(times))
    return taken[times // 2], taken[math.ceil(times * 0.95) - 1]


rows: list[tuple[str, str, str, str]] = []
passed: list[str] = []


def report(name: str, value: float, limit: float | None, unit: str, middle: float | None) -> None:
    half = "" if middle is None else f"{middle:.0f} {unit}"
    rows.append((name, half, f"{value:.0f} {unit}", "" if limit is None else f"{limit:.0f} {unit}"))
    if limit is not None and value > limit:
        passed.append(name)


def memory(name: str, limit: float | None = None) -> None:
    if (used := resident_mb()) is not None:
        report(name, used, limit, "MB", None)


memory("Memory after starting", MEMORY_MB)
fill()
login = {"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
headers["X-CSRF-Token"] = json.loads(call("POST", "/auth/login", login))["csrf_token"]
for name, path in (
    ("Tasks", "/tasks?limit=100"),
    ("Email", "/mail/emails?limit=50"),
    ("Conversations", "/conversations?limit=100"),
    ("Memories", "/memories?limit=100"),
    ("Search in everything", "/search?q=dentist"),
    ("The day", "/briefing"),
    ("The bell, every minute", "/notifications?limit=20"),
):
    middle, slow = percentiles(lambda path=path: timed(lambda: call("GET", path)), 100)
    report(name, slow, READ_MS, "ms", middle)


def first_words() -> float:
    """From sending a message to the first words. The simulated model waits after each one."""
    chat = json.loads(call("POST", "/conversations", {}))["id"]
    body = json.dumps({"content": "When was the dentist and the insurance?"}).encode()
    address = f"{BASE}/api/v1/conversations/{chat}/messages/stream"
    started = time.perf_counter()
    with opener.open(urllib.request.Request(address, body, headers), timeout=60) as answer:
        next(line for line in answer if line.startswith(b"event: content_delta"))
        taken = (time.perf_counter() - started) * 1000
        answer.read()
    return taken


middle, slow = percentiles(first_words, 20)
report("First words of an answer, without the model", slow, CHAT_MS, "ms", middle)
memory("Memory after all this", MEMORY_MB)
speech = {"text": "Tienes dos tareas para hoy y un correo sin responder.", "language": "es"}
middle, slow = percentiles(lambda: timed(lambda: call("POST", "/ai/speech", speech)), 10)
report("Reading a sentence aloud", slow, None, "ms", middle)
memory("Memory with the voice loaded")

print("| | Half take less than | 95 of 100 take less than | Limit |\n|---|---|---|---|")
for row in rows:
    print(f"| {' | '.join(row)} |")
if passed:
    sys.exit(f"over the limit: {', '.join(passed)}")
