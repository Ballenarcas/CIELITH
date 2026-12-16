"""Check a running demo from the outside: sign in, chat, and see a task written by a tool.

Usage: python infra/scripts/smoke_demo.py [base-url]
"""

import http.cookiejar
import json
import sys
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
stream = call(
    "POST",
    f"/conversations/{conversation}/messages/stream",
    {"content": "Add task: smoke test"},
)
for event in ("event: action", "event: message_completed"):
    if event not in stream:
        sys.exit(f"missing '{event}' in the reply:\n{stream}")
titles = [task["title"] for task in json.loads(call("GET", "/tasks"))["items"]]
if "smoke test" not in titles:
    sys.exit(f"the task was not stored: {titles}")
print("Demo OK: signed in, chatted, and the tool wrote a task.")
