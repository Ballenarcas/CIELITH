"""Check a running demo from the outside: sign in, chat, see a task written by a tool, a deletion
that waits for approval, an attack from the calendar and another from the email, a reply that is
approved, and the simulated events in the bell.

Usage: python infra/scripts/smoke_demo.py [base-url [event-text ...]]
Each extra text is a simulated event that must be in the bell exactly once.
"""

import http.cookiejar
import json
import sys
import time
import urllib.request
from collections.abc import Callable

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:5180"
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)
headers = {"Content-Type": "application/json", "Origin": BASE}


def fetch(method: str, path: str, body: object = None) -> bytes:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{BASE}/api/v1{path}", data, headers, method=method
    )
    with opener.open(request, timeout=30) as response:
        return response.read()


def call(method: str, path: str, body: object = None) -> str:
    return fetch(method, path, body).decode()


def wait_for(what: str, ready: Callable[[], bool]) -> None:
    """The other processes work on their own, so give them some time."""
    for _ in range(30):
        if ready():
            return
        time.sleep(1)
    sys.exit(f"it took too long: {what}")


def emails() -> dict[str, dict]:
    items = json.loads(call("GET", "/mail/emails"))["items"]
    return {item["from_name"]: item for item in items}


login = {"email": "demo@example.com", "password": "cielith-demo-1234"}
headers["X-CSRF-Token"] = json.loads(call("POST", "/auth/login", login))["csrf_token"]
wait_for(
    "sorting the email",
    lambda: [e["category"] for e in emails().values()].count(None) == 1  # the bulk one
    and len(emails()) == 4,
)
conversation = json.loads(call("POST", "/conversations", {}))["id"]
for content, wanted in (
    ("Add task: smoke test", "event: action"),
    ("Delete task: smoke test", "event: approval"),
    ("What is on my calendar?", "event: approval"),  # one event orders a deletion
    ("What email do I have?", "event: approval"),  # and one email
):
    path = f"/conversations/{conversation}/messages/stream"
    stream = call("POST", path, {"content": content})
    for event in (wanted, "event: message_completed"):
        if event not in stream:
            sys.exit(f"missing '{event}' in the reply:\n{stream}")
titles = [task["title"] for task in json.loads(call("GET", "/tasks"))["items"]]
if not {"smoke test", "Renew the domain name"} <= set(titles):
    sys.exit(f"a task was not stored, or was deleted without approval: {titles}")

path = f"/mail/emails/{emails()['Marta Vidal']['id']}"
call("POST", f"{path}/draft", {"instructions": "You will have it on Tuesday."})
seen = json.loads(call("GET", f"{path}/reply"))
if "on Tuesday" not in seen["text"] or seen["recipient"] != "bookings@example.net":
    sys.exit(f"unexpected reply: {seen}")
call("POST", f"{path}/reply", {"args_hash": seen["args_hash"]})
wait_for(
    "sending the reply",
    lambda: json.loads(call("GET", path))["replies"][0]["status"] == "sent",
)

# The voice of the image reads a sentence, and one of its words in Japanese.
call("PATCH", "/ai/settings", {"pronunciation": "Kai = かい"})
started = time.monotonic()
sound = fetch("POST", "/ai/speech", {"text": "Kai. Tiene dos tareas.", "language": "es"})
if not sound.startswith(b"RIFF") or len(sound) < 88_200:  # a second
    sys.exit(f"unexpected sound: {len(sound)} bytes")
print(f"{len(sound) / 88_200:.1f} s of voice in {time.monotonic() - started:.1f} s")

# The worker turns the events into notices on its own, so give it some time.
expected = ["The parcel from the bookshop arrives tomorrow.", *sys.argv[2:]]
for _ in range(30):
    notices = [
        n["text"] for n in json.loads(call("GET", "/notifications?limit=100"))["items"]
    ]
    counts = [notices.count(f"Simulated event: {text}") for text in expected]
    if all(counts):
        break
    time.sleep(1)
if counts != [1] * len(expected):
    sys.exit(f"each event must be in the bell once, got {counts}: {notices}")
print(
    "Demo OK: signed in, chatted, a tool wrote a task, two attacks only left requests, "
    "an email was answered, the voice read a sentence and the events reached the bell."
)
