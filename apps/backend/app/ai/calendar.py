"""Fetch and parse iCalendar (.ics) feeds with the standard library only.

Used by the read-only calendar tool. A feed URL is a credential: every failure raises a
`CalendarError` with a fixed message and no chained cause, so the URL never reaches a log or a
tool result. Recurrence rules are not expanded; an event with an RRULE is only flagged.
"""

import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from http.client import HTTPMessage
from typing import IO
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.demo import demo_ics

MAX_BYTES = 2_000_000
TIMEOUT_SECONDS = 10.0


class CalendarError(Exception):
    """The calendar could not be fetched or read. Its message never contains the URL."""


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    start: date | datetime
    end: date | datetime
    all_day: bool
    location: str | None
    description: str | None
    recurring: bool


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse a redirect to a non-https address before any request is sent to it."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.lower().startswith("https://"):
            raise CalendarError("The calendar redirected to a non-https address.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_ics(url: str) -> str:
    if get_settings().demo_mode:
        return demo_ics()  # the demo never reaches the network, whatever the link is
    if not url.lower().startswith("https://"):
        raise CalendarError("The calendar link must be https.")
    try:
        opener = urllib.request.build_opener(_HttpsOnlyRedirect)
        with opener.open(url, timeout=TIMEOUT_SECONDS) as response:
            body: bytes = response.read(MAX_BYTES + 1)
    except CalendarError:
        raise
    except Exception:
        raise CalendarError("The calendar could not be fetched.") from None
    if len(body) > MAX_BYTES:
        raise CalendarError("The calendar is too large.")
    return body.decode("utf-8", errors="replace")


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    pieces: list[str] = []  # joined once per logical line: repeated += would be quadratic
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and pieces:
            pieces.append(raw[1:])
        else:
            if pieces:
                lines.append("".join(pieces))
            pieces = [raw]
    if pieces:
        lines.append("".join(pieces))
    return lines


def _split_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """Split `NAME;P=v:value` into (NAME, params, value); a colon inside quotes is not the cut."""
    quoted = False
    for i, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            head, value = line[:i], line[i + 1 :]
            break
    else:
        return None
    name, *raw_params = head.split(";")
    params: dict[str, str] = {}
    for raw in raw_params:
        key, _, val = raw.partition("=")
        params[key.strip().upper()] = val.strip().strip('"')
    return name.strip().upper(), params, value


def _unescape(value: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(value):
        char = value[i]
        if char == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _text(value: str | None) -> str | None:
    cleaned = _unescape(value).strip() if value is not None else ""
    return cleaned or None


def _parse_time(
    value: str, params: dict[str, str], zone: tzinfo
) -> tuple[date | datetime, bool] | None:
    """Return (value, all_day) or None when unreadable."""
    value = value.strip()
    try:
        if params.get("VALUE", "").upper() == "DATE" or len(value) == 8:
            return datetime.strptime(value, "%Y%m%d").date(), True
        if value.endswith(("Z", "z")):
            utc = datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
            return utc.astimezone(zone), False  # may overflow near year 1 or 9999
        naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    except (ValueError, OverflowError):
        return None
    source = zone
    if tzid := params.get("TZID"):
        try:
            source = ZoneInfo(tzid)
        except (ValueError, OSError, LookupError):
            source = zone  # unknown zone: treat as floating
    try:
        return naive.replace(tzinfo=source).astimezone(zone), False
    except (ValueError, OverflowError):
        return None


def _build(props: dict[str, tuple[dict[str, str], str]], zone: tzinfo) -> CalendarEvent | None:
    if "DTSTART" not in props:
        return None
    start = _parse_time(props["DTSTART"][1], props["DTSTART"][0], zone)
    if start is None:
        return None
    start_value, all_day = start
    end_value: date | datetime | None = None
    if "DTEND" in props:
        parsed = _parse_time(props["DTEND"][1], props["DTEND"][0], zone)
        if parsed is not None and parsed[1] == all_day:
            end_value = parsed[0]
    if end_value is None:
        end_value = start_value + timedelta(days=1) if all_day else start_value
    return CalendarEvent(
        title=_text(props.get("SUMMARY", ({}, ""))[1]) or "(no title)",
        start=start_value,
        end=end_value,
        all_day=all_day,
        location=_text(props.get("LOCATION", ({}, ""))[1]),
        description=_text(props.get("DESCRIPTION", ({}, ""))[1]),
        recurring="RRULE" in props,
    )


def parse_events(text: str, zone: tzinfo) -> list[CalendarEvent]:
    events: list[CalendarEvent] = []
    props: dict[str, tuple[dict[str, str], str]] | None = None
    depth = 0  # nested components inside a VEVENT (VALARM...)
    for line in _unfold(text):
        parts = _split_line(line)
        if parts is None:
            continue
        name, params, value = parts
        if name == "BEGIN":
            if props is None:
                if value.strip().upper() == "VEVENT":
                    props, depth = {}, 0
            else:
                depth += 1
        elif name == "END":
            if props is None:
                continue
            if depth:
                depth -= 1
            else:
                try:
                    event = _build(props, zone)
                except (ValueError, OverflowError):
                    event = None  # e.g. all-day 9999-12-31 + 1 day
                if event is not None:
                    events.append(event)
                props = None
        elif props is not None and depth == 0:
            props.setdefault(name, (params, value))
    return events


def read_events(urls: list[str], zone: tzinfo) -> tuple[list[CalendarEvent], int]:
    """The events of every calendar, and how many calendars could not be read.

    Raises CalendarError when none could, so an outage never looks like an empty agenda.
    """
    events: list[CalendarEvent] = []
    failed = 0
    for url in urls:
        try:
            text = fetch_ics(url)
        except CalendarError:
            failed += 1
            continue
        if "BEGIN:VCALENDAR" not in text.upper():  # e.g. a sign-in page
            failed += 1
            continue
        events.extend(parse_events(text, zone))
    if failed == len(urls):
        raise CalendarError("No calendar could be read.")
    return events, failed
