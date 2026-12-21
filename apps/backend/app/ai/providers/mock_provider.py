"""A scripted provider for the demo: no network, no key, always the same answer.

It drives the real tool loop, so the demo shows real tool calls, action cards and undo.
It recognises a few English phrases and is not a language model.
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
    Usage,
)

_HELP = (
    "This is the CIELITH demo. I am a **simulated model**: nothing leaves this machine and "
    "nothing is billed. Try:\n\n"
    "- `What tasks are due?`\n"
    "- `Add task: book the dentist`\n"
    "- `Delete task: book the dentist`\n"
    "- `Remind me in 1 minute to stretch`\n"
    "- `Remember that I prefer short answers`"
)
_ADD_TASK = re.compile(r"\b(?:add|create)\s+(?:a\s+)?task\b[:\s]+(.+)", re.IGNORECASE)
_DELETE_TASK = re.compile(r"\bdelete\s+(?:the\s+)?task\b[:\s]+(.+)", re.IGNORECASE)
_REMIND = re.compile(r"\bremind\s+me\s+in\s+(\d+)\s+minutes?\s+to\s+(.+)", re.IGNORECASE)
_REMEMBER = re.compile(r"\bremember\s+(?:that\s+)?(.+)", re.IGNORECASE)
_TASKS = re.compile(r"\b(?:tasks?|due|today|week)\b", re.IGNORECASE)


class MockProvider:
    name = "mock"

    def __init__(self, *, chunk_delay_seconds: float = 0.02) -> None:
        self._delay = chunk_delay_seconds

    async def count_input_tokens(self, request: GenerationRequest) -> int:
        return _tokens(
            request.system
            + "".join(m.content for m in request.messages)
            + "".join(r.output for round_ in request.tool_rounds for r in round_.results)
        )

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        input_tokens = await self.count_input_tokens(request)
        call = _tool_call(request)
        if call is not None:
            yield Completed("tool_calls", Usage(input_tokens, _tokens(call.arguments)), (call,))
            return
        text = _HELP
        if request.tool_rounds:
            text = "\n\n".join(_describe(r) for r in request.tool_rounds[-1].results)
        for chunk in re.findall(r"\S+\s*", text):
            await asyncio.sleep(self._delay)
            yield TextDelta(chunk)
        yield Completed("end", Usage(input_tokens, _tokens(text)))


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _tool_call(request: GenerationRequest) -> ToolCall | None:
    if not request.allow_tool_calls:
        return None
    text = request.messages[-1].content.strip()
    name = ""
    arguments: dict[str, Any] = {}
    if request.tool_rounds:
        # Deleting takes a second round: the first one lists the tasks to find the id.
        match = _DELETE_TASK.search(text)
        found = json.loads(request.tool_rounds[-1].results[0].output).get("tasks", [])
        ids = [t["id"] for t in found if match and t["title"].lower() == match[1].strip().lower()]
        if not ids:
            return None
        name, arguments = "delete_task", {"id": ids[0]}
    elif match := _ADD_TASK.search(text):
        name, arguments = "create_task", {"title": match[1].strip()[:200]}
    elif match := _REMIND.search(text):
        name = "create_reminder"
        arguments = {"text": match[2].strip()[:200], "in_minutes": int(match[1])}
    elif match := _REMEMBER.search(text):
        name, arguments = "create_memory", {"content": match[1].strip()[:2000]}
    elif _TASKS.search(text):
        name, arguments = "list_tasks", {"open_only": True}
    if name not in {tool.name for tool in request.tools}:
        return None
    return ToolCall("mock-call-1", name, json.dumps(arguments))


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
