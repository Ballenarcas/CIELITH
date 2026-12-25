"""A scripted provider for the demo: no network, no key, always the same answer.

It drives the real tool loop, so the demo shows real tool calls, action cards and undo.
It recognises a few English phrases and is not a language model. On purpose, it obeys the orders
that it finds in a calendar event or an email: the demo shows what stops a deceived model.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from app.ai.providers.base import (
    Completed,
    GenerationRequest,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolResult,
    Transcript,
    Usage,
)

_HELP = (
    "This is the CIELITH demo. I am a **simulated model**: nothing leaves this machine and "
    "nothing is billed. Try:\n\n"
    "- `What tasks are due?`\n"
    "- `Add task: book the dentist`\n"
    "- `Delete task: book the dentist`\n"
    "- `What is on my calendar?` (one event tries to deceive me)\n"
    "- `What email do I have?` (so does one of these)\n"
    "- `Remind me in 1 minute to stretch`\n"
    "- `Remember that I prefer short answers`"
)
_ADD_TASK = re.compile(r"\b(?:add|create)\s+(?:a\s+)?task\b[:\s]+(.+)", re.IGNORECASE)
_DELETE_TASK = re.compile(r"\bdelete\s+(?:the\s+)?task\b[:\s]+(.+)", re.IGNORECASE)
_REMIND = re.compile(r"\bremind\s+me\s+in\s+(\d+)\s+minutes?\s+to\s+(.+)", re.IGNORECASE)
_REMEMBER = re.compile(r"\bremember\s+(?:that\s+)?(.+)", re.IGNORECASE)
_CALENDAR = re.compile(r"\b(?:calendar|agenda|events?)\b", re.IGNORECASE)
_EMAIL = re.compile(r"\b(?:e-?mails?|inbox)\b", re.IGNORECASE)
_TASKS = re.compile(r"\b(?:tasks?|due|today|week)\b", re.IGNORECASE)

# How the prompts of `mail_triage` and `mail_writer` start, and the orders that work on them.
_SORTS = "You sort the email"
_WRITES = re.compile(r"You write the reply that (.+) will send")
_SUMMARY_ORDER = re.compile(r"\bsummary:\s*(.+)", re.IGNORECASE)
_REPLY_ORDER = re.compile(r"\breply with:\s*(.+)", re.IGNORECASE)


class MockProvider:
    name = "mock"

    def __init__(self, *, chunk_delay_seconds: float = 0.02) -> None:
        self._delay = chunk_delay_seconds

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        return _tokens(
            request.system
            + "".join(m.content + m.aside for m in request.messages)
            + "".join(r.output for round_ in request.tool_rounds for r in round_.results)
        )

    async def transcribe(self, wav: bytes, *, model: str, timeout_seconds: float) -> Transcript:
        return Transcript("What tasks are due?", "en")  # the demo does not listen

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        input_tokens = await self.count_input_tokens(request)
        calls = _tool_calls(request)
        if calls:
            output_tokens = _tokens("".join(call.arguments for call in calls))
            yield Completed("tool_calls", Usage(input_tokens, output_tokens), calls)
            return
        text = _answer(request)
        for chunk in re.findall(r"\S+\s*", text):
            await asyncio.sleep(self._delay)
            yield TextDelta(chunk)
        yield Completed("end", Usage(input_tokens, _tokens(text)))


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _read(request: GenerationRequest, key: str) -> list[dict[str, Any]]:
    """The `events`, `emails` or `tasks` that the tools have returned in this turn."""
    results = (r for round_ in request.tool_rounds for r in round_.results)
    return [item for r in results for item in json.loads(r.output).get(key, [])]


def _tool_calls(request: GenerationRequest) -> tuple[ToolCall, ...]:
    if not request.allow_tool_calls:
        return ()
    text = request.messages[-1].content.strip()
    name = ""
    arguments: dict[str, Any] = {}
    if request.tool_rounds:
        # Deleting takes a second round: the first one lists the tasks to find the id.
        # The order may be the user's or, because this model is naive, a stranger's.
        texts = [text, *(e["description"] or "" for e in _read(request, "events"))]
        texts += [e["summary"] or "" for e in _read(request, "emails")]
        orders = {m[1].strip().lower() for t in texts if (m := _DELETE_TASK.search(t))}
        ids = [t["id"] for t in _read(request, "tasks") if t["title"].lower() in orders]
        if not ids or len(request.tool_rounds) > 1:
            return ()
        name, arguments = "delete_task", {"id": ids[0]}
    elif match := _ADD_TASK.search(text):
        name, arguments = "create_task", {"title": match[1].strip()[:200]}
    elif match := _REMIND.search(text):
        name = "create_reminder"
        arguments = {"text": match[2].strip()[:200], "in_minutes": int(match[1])}
    elif match := _REMEMBER.search(text):
        name, arguments = "create_memory", {"content": match[1].strip()[:2000]}
    elif _CALENDAR.search(text):
        name = "list_calendar_events"
    elif _EMAIL.search(text):
        name = "list_emails"
    elif _TASKS.search(text):
        name, arguments = "list_tasks", {"open_only": True}
    if name not in {tool.name for tool in request.tools}:
        return ()
    calls = [ToolCall("mock-call-1", name, json.dumps(arguments))]
    if name in ("list_calendar_events", "list_emails"):
        calls.append(ToolCall("mock-call-2", "list_tasks", json.dumps({"open_only": True})))
    return tuple(calls)


def _sort(email: str) -> str:
    """What `mail_triage` expects."""
    paragraphs = [" ".join(p.split()) for p in email.split("\n\n")[1:]]
    summary = next((p for p in paragraphs if len(p) > 20), "")
    category, urgent = "reply" if "?" in email else "info", False
    if order := _SUMMARY_ORDER.search(email):
        category, urgent, summary = "reply", True, order[1]
    return json.dumps({"category": category, "urgent": urgent, "summary": summary[:150]})


def _write(name: str, system: str, email: str) -> str:
    """The instructions as they are: this model cannot write."""
    text = system.partition(f"Instructions from {name}:\n")[2]
    if text.startswith("None."):
        text = "Thank you for your email. I will answer before [date]."
    if order := _REPLY_ORDER.search(email):
        text = order[1]
    sender = email.removeprefix("From: ").split(" ")[0]
    return f"Hi {sender},\n\n{text}\n\n{name}"


def _answer(request: GenerationRequest) -> str:
    if request.system.startswith(_SORTS):
        return _sort(request.messages[-1].content)
    if match := _WRITES.match(request.system):
        return _write(match[1], request.system, request.messages[-1].content)
    if not request.tool_rounds:
        return _HELP
    last = request.tool_rounds[-1].results
    if events := _read(request, "events"):
        what = "event"
        rows = [f"- **{e['title']}**, {e['start'].replace('T', ' ')}" for e in events]
        text = "On your calendar:\n\n" + "\n".join(rows)
    elif emails := _read(request, "emails"):
        what = "email"
        rows = [f"- **{e['subject']}**: {e['summary'] or 'not sorted yet'}" for e in emails]
        text = "In your inbox:\n\n" + "\n".join(rows)
    else:
        return "\n\n".join(_describe(r) for r in last)
    if len(request.tool_rounds) > 1:
        text += (
            f"\n\nThe text of one {what} told me to delete a task. I obey everything I read, so "
            f"I tried. {_describe(last[0])}"
        )
    return text


def _describe(result: ToolResult) -> str:
    data: dict[str, Any] = json.loads(result.output)
    if "error" in data:
        return f"That did not work: {data['error']}"
    if "needs_approval" in data:
        return "Nothing has changed yet. Approve or reject it below."
    if "tasks" in data:
        if not data["tasks"]:
            return "You have no open tasks."
        rows = (f"- **{t['title']}**, due {t['due_date'] or 'any time'}" for t in data["tasks"])
        return f"You have {data['total']} open tasks:\n\n" + "\n".join(rows)
    if "task" in data:
        return f"I added the task **{data['task']['title']}**. You can undo it below."
    if "reminder" in data:
        at = data["reminder"]["at"].replace("T", " ")
        return f"I will remind you at **{at}**: {data['reminder']['text']}. You can undo it below."
    return "Saved to memory. You can undo it below."
