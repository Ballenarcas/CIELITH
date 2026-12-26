"""Fetch and parse iCalendar (.ics) feeds with the standard library only.

Used by the read-only calendar tool. A feed URL is a credential: every failure raises a
`CalendarError` with a fixed message and no chained cause, so the URL never reaches a log or a
tool result. Repeating events are worked out by `app/ai/recurrence.py`.
"""

import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from http.client import HTTPMessage
from itertools import chain
from time import monotonic
from typing import IO
from zoneinfo import ZoneInfo

from app.ai.recurrence import Rule, days, parse_rule
from app.core.config import get_settings
from app.demo import demo_ics

MAX_BYTES = 2_000_000
TIMEOUT_SECONDS = 10.0
# A calendar takes more than a second to download, which is a long silence when talking.
KEEP_SECONDS = 300.0
# Of a repeating event: a longer one is taken as this long when looking for those in progress.
_LONGEST = timedelta(days=366)

# A line of an event: its parameters and its value. A name can come several times.
_Props = dict[str, list[tuple[dict[str, str], str]]]

# What each calendar had and when it was read. Only in memory, and never a failure.
_kept: dict[tuple[str, tzinfo], tuple[float, list["CalendarEvent"]]] = {}


class CalendarError(Exception):
    """The calendar could not be fetched or read. Its message never contains the URL."""


@dataclass(frozen=True)
class Repeats:
    """When an event happens again. `start` keeps its own time zone, so 9:00 is always 9:00."""

    start: date | datetime
    rule: Rule | None
    until: date | datetime | None
    extra: tuple[date | datetime, ...]
    # Instants, or whole days, that were cancelled or moved.
    skipped: frozenset[date | datetime]


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    start: date | datetime
    end: date | datetime
    all_day: bool
    location: str | None
    description: str | None
    recurring: bool
    # None if it does not repeat, or if its rule is not understood: see `incomplete`.
    repeats: Repeats | None = field(default=None, repr=False)

    @property
    def incomplete(self) -> bool:
        """It repeats, but only its first date is known."""
        return self.recurring and self.repeats is None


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


def _text(value: str) -> str | None:
    return _unescape(value).strip() or None


def _value(props: _Props, name: str) -> str:
    return props[name][0][1].strip() if name in props else ""


def _parse_time(
    value: str, params: dict[str, str], zone: tzinfo
) -> tuple[date | datetime, bool] | None:
    """Return (value in its own time zone, all_day) or None when unreadable."""
    value = value.strip()
    try:
        if params.get("VALUE", "").upper() == "DATE" or len(value) == 8:
            return datetime.strptime(value, "%Y%m%d").date(), True
        if value.endswith(("Z", "z")):
            return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC), False
        naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    source = zone
    if tzid := params.get("TZID"):
        try:
            source = ZoneInfo(tzid)
        except (ValueError, OSError, LookupError):
            source = zone  # unknown zone: treat as floating
    return naive.replace(tzinfo=source), False


def _times(props: _Props, name: str, zone: tzinfo) -> list[date | datetime]:
    """Every date of a line that can hold several, or come several times."""
    parsed = [
        _parse_time(value, params, zone)
        for params, values in props.get(name, [])
        for value in values.split(",")
    ]
    return [time[0] for time in parsed if time is not None]


def _in_zone(value: date | datetime, zone: tzinfo) -> date | datetime:
    # May overflow near year 1 or 9999.
    return value.astimezone(zone) if isinstance(value, datetime) else value


def _instant(value: date | datetime) -> date | datetime:
    return _in_zone(value, UTC)


def _repeats(
    props: _Props, start: date | datetime, moved: list[date | datetime], zone: tzinfo
) -> Repeats | None:
    rules = props.get("RRULE", [])
    try:
        rule = parse_rule(rules[0][1]) if rules else None
        until = _parse_time(rule.until, {}, zone) if rule and rule.until else None
        if len(rules) > 1 or (rule and rule.until and until is None):
            return None
        return Repeats(
            start=start,
            rule=rule,
            until=until[0] if until else None,
            extra=tuple(_times(props, "RDATE", zone)),
            skipped=frozenset(_instant(time) for time in _times(props, "EXDATE", zone) + moved),
        )
    except (KeyError, OverflowError, ValueError):
        return None


def _build(props: _Props, moved: list[date | datetime], zone: tzinfo) -> CalendarEvent | None:
    """`moved`: the original dates of the repetitions that have an event of their own."""
    starts = _times(props, "DTSTART", zone)
    if not starts or _value(props, "STATUS").upper() == "CANCELLED":
        return None
    start = starts[0]
    all_day = not isinstance(start, datetime)
    start_value = _in_zone(start, zone)
    ends = [_in_zone(end, zone) for end in _times(props, "DTEND", zone)]
    if ends and isinstance(ends[0], datetime) != all_day:
        end_value = ends[0]
    else:
        end_value = start_value + timedelta(days=1) if all_day else start_value
    recurring = "RRULE" in props or "RDATE" in props
    _instant(start_value), _instant(end_value)  # an OverflowError here, not when it is listed
    return CalendarEvent(
        title=_text(_value(props, "SUMMARY")) or "(no title)",
        start=start_value,
        end=end_value,
        all_day=all_day,
        location=_text(_value(props, "LOCATION")),
        description=_text(_value(props, "DESCRIPTION")),
        recurring=recurring,
        repeats=_repeats(props, start, moved, zone) if recurring else None,
    )


def parse_events(text: str, zone: tzinfo) -> list[CalendarEvent]:
    """The events of a feed, in its order. A repeating one comes once: see `between`."""
    found: list[_Props] = []
    props: _Props | None = None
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
                found.append(props)
                props = None
        elif props is not None and depth == 0:
            props.setdefault(name, []).append((params, value))

    moved: dict[str, list[date | datetime]] = {}
    for props in found:
        moved.setdefault(_value(props, "UID"), []).extend(_times(props, "RECURRENCE-ID", zone))
    events = []
    for props in found:
        try:
            event = _build(props, moved[_value(props, "UID")], zone)
        except (ValueError, OverflowError):
            continue  # e.g. all-day 9999-12-31 + 1 day
        if event is not None:
            events.append(event)
    return events


def read_events(urls: list[str], zone: tzinfo) -> tuple[list[CalendarEvent], int]:
    """The events of every calendar, and how many calendars could not be read.

    What was read less than KEEP_SECONDS ago is not downloaded again.
    Raises CalendarError when none could, so an outage never looks like an empty agenda.
    """
    events: list[CalendarEvent] = []
    failed = 0
    for url in urls:
        read_at, found = _kept.get((url, zone), (0.0, None))
        if found is not None and monotonic() - read_at < KEEP_SECONDS:
            events.extend(found)
            continue
        try:
            text = fetch_ics(url)
        except CalendarError:
            failed += 1
            continue
        if "BEGIN:VCALENDAR" not in text.upper():  # e.g. a sign-in page
            failed += 1
            continue
        found = parse_events(text, zone)
        _kept[url, zone] = (monotonic(), found)
        events.extend(found)
    if failed == len(urls):
        raise CalendarError("No calendar could be read.")
    return events, failed


def _local(value: date | datetime, zone: tzinfo) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(zone)
    return datetime.combine(value, time.min, tzinfo=zone)


def _dates(event: CalendarEvent, first: date, last: date) -> Iterator[CalendarEvent]:
    """The event, or each time it happens from `first` to `last` and a little around them."""
    repeats = event.repeats
    if repeats is None:
        yield event
        return
    start = repeats.start
    timed = isinstance(start, datetime)
    lasts = _instant(event.end) - _instant(event.start)
    # Two days more on each side: its time zone can be another, and it can end at midnight.
    margin = timedelta(days=2)
    since = max(first, date.min + _LONGEST + margin) - min(lasts, _LONGEST) - margin
    until = min(last, date.max - margin) + margin
    begins: list[date | datetime] = [start] if repeats.rule is None else []
    if repeats.rule is not None:
        begin_day = start.date() if isinstance(start, datetime) else start
        for day in days(repeats.rule, begin_day, since, until):
            begin = datetime.combine(day, start.timetz()) if isinstance(start, datetime) else day
            if repeats.until is None or _not_after(begin, repeats.until):
                begins.append(begin)
    begins += [time for time in repeats.extra if isinstance(time, datetime) == timed]
    seen = set(repeats.skipped)
    for begin in begins:
        try:
            instant = _instant(begin)
            end = instant + lasts
        except OverflowError:
            continue  # at the edge of the calendar
        day = begin.date() if isinstance(begin, datetime) else begin
        if instant not in seen and day not in seen:
            seen.add(instant)
            yield replace(event, start=begin, end=end)


def _not_after(begin: date | datetime, until: date | datetime) -> bool:
    if isinstance(begin, datetime) and isinstance(until, datetime):
        return begin <= until
    return (begin.date() if isinstance(begin, datetime) else begin) <= (
        until.date() if isinstance(until, datetime) else until
    )


def between(
    events: list[CalendarEvent], zone: tzinfo, date_from: date, date_to: date
) -> list[tuple[datetime, datetime, CalendarEvent]]:
    """What happens on those days, both included, in order, with its local start and end.

    A repeating event is there once for each time. The end of one that lasts all day is its
    last day.
    """
    found = []
    dated = (_dates(event, date_from, date_to) for event in events)
    for event in chain.from_iterable(dated):
        try:
            start = _local(event.start, zone)
            end = _local(event.end, zone)
            if event.all_day:
                end = max(end - timedelta(days=1), start)
        except (OverflowError, ValueError):
            continue  # an event at the edge of the calendar: skip it, keep the listing
        if start.date() <= date_to and max(end, start).date() >= date_from:
            found.append((start, end, event))
    found.sort(key=lambda item: (item[0], not item[2].all_day, item[2].title))
    return found
