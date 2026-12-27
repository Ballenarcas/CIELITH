"""HTTP for the provider adapters: one request, answered whole or as an event stream.

Adapters say what to send and what the answer means. Timeouts, retries, event parsing and
the mapping of failures to `ProviderError` live here. No error carries anything the provider
wrote: a response body can repeat the prompt, and an HTTP exception can repeat a header.
"""

import asyncio
import json
import random
import re
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import httpx

from app.ai.providers.base import ErrorKind, ProviderError

CONNECT_TIMEOUT_SECONDS = 10.0
FIRST_RETRY_DELAY_SECONDS = 0.5
MAX_RETRY_DELAY_SECONDS = 8.0
# A provider that asks for a longer wait is not retried.
MAX_RETRY_AFTER_SECONDS = 120.0

Body = tuple[bytes, str]  # the content and its type

_LINE_END = re.compile(rb"\r\n|\r|\n")


class EventParser:
    """Server-sent events from chunks cut anywhere. Returns the data of each event.

    Lines are split as bytes, and only where the format says: `str.splitlines` would also
    split at U+2028, which JSON allows inside a string.
    """

    def __init__(self) -> None:
        self._pending = b""
        self._data: list[str] = []

    def feed(self, chunk: bytes) -> list[str]:
        buffer = self._pending + chunk
        # A final CR may be half of a CRLF: wait for the next chunk to know.
        held = b"\r" if buffer.endswith(b"\r") else b""
        *lines, rest = _LINE_END.split(buffer[: len(buffer) - len(held)])
        self._pending = rest + held
        events = []
        for line in lines:
            if not line:
                if self._data:
                    events.append("\n".join(self._data))
                    self._data = []
                continue
            # Comments (a leading colon) and the other fields are not needed: both
            # providers repeat the event name inside the data.
            name, _, value = line.partition(b":")
            if name == b"data":
                self._data.append(value.removeprefix(b" ").decode("utf-8", errors="replace"))
        return events


class ProviderTransport:
    def __init__(
        self,
        provider: str,
        base_url: str,
        headers: dict[str, str],
        *,
        max_retries: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._provider = provider
        self._base_url = base_url
        self._headers = headers
        self._max_retries = max_retries
        self._client = httpx.AsyncClient(transport=transport)

    async def post(self, path: str, payload: dict[str, Any], read_timeout: float) -> dict[str, Any]:
        """The whole JSON answer."""
        return await self._answer(path, _json_body(payload), read_timeout)

    async def upload(
        self, path: str, fields: dict[str, str], file: tuple[str, bytes], read_timeout: float
    ) -> dict[str, Any]:
        """Send a form with a file. The whole JSON answer."""
        # Only to have httpx write the form: this request is never sent.
        form = httpx.Request("POST", self._base_url, data=fields, files={"file": file})
        body = (form.read(), form.headers["Content-Type"])
        return await self._answer(path, body, read_timeout)

    async def _answer(self, path: str, body: Body, read_timeout: float) -> dict[str, Any]:
        deadline = _deadline(read_timeout)
        response = await self._open(path, body, read_timeout, deadline)
        try:
            answer = b"".join([chunk async for chunk in self._chunks(response, deadline)])
        finally:
            await response.aclose()
        return self._json_object(answer)

    async def events(
        self, path: str, payload: dict[str, Any], read_timeout: float
    ) -> AsyncGenerator[dict[str, Any], None]:
        """The JSON object of each event. Close it (`aclosing`) to close the connection."""
        deadline = _deadline(read_timeout)
        response = await self._open(path, _json_body(payload), read_timeout, deadline)
        try:
            parser = EventParser()
            async for chunk in self._chunks(response, deadline):
                for data in parser.feed(chunk):
                    if data == "[DONE]":
                        return
                    yield self._json_object(data)
        finally:
            await response.aclose()

    async def _open(
        self, path: str, body: Body, read_timeout: float, deadline: float
    ) -> httpx.Response:
        """Send, and retry only here: once an answer has started nothing is sent again."""
        content, content_type = body
        limits = httpx.Timeout(read_timeout, connect=min(read_timeout, CONNECT_TIMEOUT_SECONDS))
        attempt = 0
        while True:
            wait: float | None = None  # what the provider asks for
            try:
                request = self._client.build_request(
                    "POST",
                    self._base_url + path,
                    content=content,
                    headers={**self._headers, "Content-Type": content_type},
                    timeout=limits,
                )
                async with asyncio.timeout_at(deadline):
                    response = await self._client.send(request, stream=True)
            except (TimeoutError, httpx.RequestError) as exc:
                error, retry = self._failure(exc), not isinstance(exc, TimeoutError)
            else:
                if response.is_success:
                    return response
                await response.aclose()  # unread on purpose
                error = ProviderError(
                    _kind_of(response.status_code), self._provider, f"HTTP {response.status_code}"
                )
                wait = _retry_after(response.headers)
                retry = _is_retryable(response)
            # Raised outside `except`, so the HTTP exception is not chained to it.
            if not retry or attempt >= self._max_retries:
                raise error
            if wait is None:
                backoff = min(FIRST_RETRY_DELAY_SECONDS * 2**attempt, MAX_RETRY_DELAY_SECONDS)
                wait = backoff * random.uniform(0.75, 1)  # noqa: S311  # jitter, not a secret
            if wait > MAX_RETRY_AFTER_SECONDS or _now() + wait >= deadline:
                raise error
            await asyncio.sleep(wait)
            attempt += 1

    async def _chunks(self, response: httpx.Response, deadline: float) -> AsyncIterator[bytes]:
        chunks = response.aiter_bytes()
        while True:
            error: ProviderError | None = None
            chunk = b""
            try:
                # Around each read and never around a `yield`: a timeout must not cancel
                # whatever the consumer is doing.
                async with asyncio.timeout_at(deadline):
                    chunk = await anext(chunks)
            except StopAsyncIteration:
                return
            except (TimeoutError, httpx.RequestError) as exc:
                error = self._failure(exc)
            if error is not None:
                raise error
            yield chunk

    def _failure(self, exc: Exception) -> ProviderError:
        timed_out = isinstance(exc, TimeoutError | httpx.TimeoutException)
        kind: ErrorKind = "timeout" if timed_out else "unavailable"
        return ProviderError(kind, self._provider, type(exc).__name__)

    def _json_object(self, text: str | bytes) -> dict[str, Any]:
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise ProviderError("unknown", self._provider, "the answer is not a JSON object")
        return value


def _json_body(payload: dict[str, Any]) -> Body:
    return json.dumps(payload).encode(), "application/json"


def _now() -> float:
    return asyncio.get_running_loop().time()


def longest_call_seconds(read_timeout: float) -> float:
    """`read_timeout` is for each read. The whole call, retries included, can take twice that."""
    return 2 * read_timeout


def _deadline(read_timeout: float) -> float:
    return _now() + longest_call_seconds(read_timeout)


def _kind_of(status: int) -> ErrorKind:
    if status in (401, 403):
        return "auth"
    if status in (402, 429):  # 402: a billing problem on the provider account
        return "rate_limit"
    if status in (400, 404):
        return "invalid_request"
    return "unavailable" if status >= 500 else "unknown"


def _is_retryable(response: httpx.Response) -> bool:
    # Not a standard header, but both providers send it and it has the last word.
    said = response.headers.get("x-should-retry")
    if said in ("true", "false"):
        return bool(said == "true")
    return response.status_code in (408, 409, 429) or response.status_code >= 500


def _retry_after(headers: httpx.Headers) -> float | None:
    """The seconds the provider asks to wait, or None when it says nothing usable."""
    for name, divisor in (("retry-after-ms", 1000), ("retry-after", 1)):
        try:
            seconds = float(headers.get(name, "")) / divisor
        except ValueError:
            continue
        if seconds > 0:  # also false for "nan"
            return seconds
    return None
