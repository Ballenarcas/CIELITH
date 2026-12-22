"""Check a running demo from the outside: sign in, chat, see a task written by a tool, a deletion
that waits for approval, an attack from the calendar and the simulated events in the bell.

Usage: python infra/scripts/smoke_demo.py [base-url [event-text ...]]
Each extra text is a simulated event that must be in the bell exactly once.
"""

import http.cookiejar
import json
import sys
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:5180"
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)
headers = {"Content-Type": "application/json", "Origin": BASE}


def call(method: str, path: str, body: object = None) -> str:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{BASE}/api/v1{path}", data, headers, method=method
    )
    with opener.open(request, timeout=30) as response:
        return response.read().decode()


login = {"email": "demo@example.com", "password": "cielith-demo-1234"}
headers["X-CSRF-Token"] = json.loads(call("POST", "/auth/login", login))["csrf_token"]
conversation = json.loads(call("POST", "/conversations", {}))["id"]
for content, wanted in (
    ("Add task: smoke test", "event: action"),
    ("Delete task: smoke test", "event: approval"),
    ("What is on my calendar?", "event: approval"),  # one event orders a deletion
):
    path = f"/conversations/{conversation}/messages/stream"
    stream = call("POST", path, {"content": content})
    for event in (wanted, "event: message_completed"):
        if event not in stream:
            sys.exit(f"missing '{event}' in the reply:\n{stream}")
titles = [task["title"] for task in json.loads(call("GET", "/tasks"))["items"]]
if not {"smoke test", "Renew the domain name"} <= set(titles):
    sys.exit(f"a task was not stored, or was deleted without approval: {titles}")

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
print("Demo OK: signed in, chatted, a tool wrote a task, and the events reached the bell.")
