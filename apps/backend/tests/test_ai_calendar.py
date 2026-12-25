"""Tests for the iCalendar fetcher and parser. No network, fake URLs only."""

import io
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPMessage
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.ai import calendar
from app.ai.calendar import CalendarError, between, fetch_ics, parse_events

URL = "https://calendar.test/secret-token.ics"
MADRID = timezone(timedelta(hours=1))


def _ics(*vevents: str) -> str:
    body = "\r\n".join(vevents)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{body}\r\nEND:VCALENDAR\r\n"


def _ev(*lines: str) -> str:
    return "\r\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT"])


def test_all_day_with_and_without_dtend() -> None:
    text = _ics(
        _ev("SUMMARY:A", "DTSTART;VALUE=DATE:20261210", "DTEND;VALUE=DATE:20261212"),
        _ev("SUMMARY:B", "DTSTART:20261215"),
    )
    a, b = parse_events(text, MADRID)
    assert (a.all_day, a.start, a.end) == (True, date(2026, 12, 10), date(2026, 12, 12))
    assert (b.all_day, b.start, b.end) == (True, date(2026, 12, 15), date(2026, 12, 16))


def test_utc_is_converted_to_zone_and_missing_dtend_is_start() -> None:
    (event,) = parse_events(_ics(_ev("SUMMARY:U", "DTSTART:20261210T090000Z")), MADRID)
    assert event.start == datetime(2026, 12, 10, 10, 0, tzinfo=MADRID)
    assert event.end == event.start
    assert not event.all_day


def test_tzid_is_converted_and_unknown_or_floating_use_zone() -> None:
    text = _ics(
        _ev("SUMMARY:T", "DTSTART;TZID=UTC:20261210T090000"),
        _ev("SUMMARY:X", "DTSTART;TZID=Nowhere/Land:20261210T090000"),
        _ev("SUMMARY:F", "DTSTART:20261210T090000"),
    )
    t, x, f = parse_events(text, MADRID)
    assert t.start == datetime(2026, 12, 10, 10, 0, tzinfo=MADRID)
    assert x.start == datetime(2026, 12, 10, 9, 0, tzinfo=MADRID)
    assert f.start == datetime(2026, 12, 10, 9, 0, tzinfo=MADRID)
    assert isinstance(t.start, datetime)
    assert t.start.utcoffset() == timedelta(hours=1)


def test_folded_lines_and_escapes() -> None:
    text = (
        "BEGIN:VEVENT\nSUMMARY:Entrega\n  de pr\n\tactica\nDESCRIPTION:a\\nb\\, c\\; d\\\\e\n"
        'LOCATION;X-ALT="a:b":Aula 1\nDTSTART:20261210\nEND:VEVENT\n'
    )
    (event,) = parse_events(text, MADRID)
    assert event.title == "Entrega de practica"
    assert event.description == "a\nb, c; d\\e"
    assert event.location == "Aula 1"


def test_case_insensitive_names_and_blank_fields() -> None:
    text = "begin:vevent\nsummary:  \ndtstart;value=date:20261210\nlocation: \nend:vevent\n"
    (event,) = parse_events(text, MADRID)
    assert event.title == "(no title)"
    assert event.location is None
    assert event.description is None
    assert event.all_day


def test_rrule_flag() -> None:
    text = _ics(_ev("SUMMARY:R", "DTSTART:20261210", "RRULE:FREQ=WEEKLY"), _ev("DTSTART:20261211"))
    r, plain = parse_events(text, MADRID)
    assert r.recurring and not plain.recurring


# --- repeating events ---

EUROPE = ZoneInfo("Europe/Madrid")


def _starts(text: str, first: date, last: date, zone: Any = EUROPE) -> list[str]:
    found = between(parse_events(text, zone), zone, first, last)
    return [f"{start:%m-%d %H:%M} {event.title}" for start, _, event in found]


def _series(*lines: str, start: str = "DTSTART;TZID=Europe/Madrid:20261001T090000") -> str:
    return _ev("SUMMARY:S", "UID:1", start, *lines)


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        # From Thursday, 1 October 2026; what is seen is November.
        ("FREQ=WEEKLY", [5, 12, 19, 26]),
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TH", [9, 12, 23, 26]),
        ("FREQ=DAILY;INTERVAL=10", [10, 20, 30]),
        ("FREQ=DAILY;BYDAY=SA,SU;COUNT=12", [1, 7, 8]),
        ("FREQ=MONTHLY", [1]),
        ("FREQ=MONTHLY;BYDAY=2MO,-1FR", [9, 27]),
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", [30]),
        ("FREQ=MONTHLY;BYMONTHDAY=31,-2", [29]),
        ("FREQ=YEARLY;BYMONTH=11;BYDAY=4TH", [26]),
        ("FREQ=YEARLY", []),
        ("FREQ=WEEKLY;UNTIL=20261112T080000Z", [5, 12]),
        ("FREQ=WEEKLY;UNTIL=20261112T075959Z", [5]),
        ("FREQ=WEEKLY;UNTIL=20261112", [5, 12]),
    ],
)
def test_the_days_of_a_repeating_event(rule: str, expected: list[int]) -> None:
    got = _starts(_ics(_series(f"RRULE:{rule}")), date(2026, 11, 1), date(2026, 11, 30))
    assert got == [f"11-{day:02} 09:00 S" for day in expected]


def test_it_keeps_its_own_hour_when_the_clocks_change() -> None:
    # Madrid leaves summer time on 25 October and New York on 1 November.
    text = _ics(
        _series("RRULE:FREQ=WEEKLY"),
        _ev("SUMMARY:NY", "DTSTART;TZID=America/New_York:20261001T090000", "RRULE:FREQ=WEEKLY"),
    )
    assert _starts(text, date(2026, 10, 22), date(2026, 11, 5)) == [
        "10-22 09:00 S",
        "10-22 15:00 NY",
        "10-29 09:00 S",
        "10-29 14:00 NY",
        "11-05 09:00 S",
        "11-05 15:00 NY",
    ]


def test_dates_that_were_cancelled_moved_or_added() -> None:
    text = _ics(
        _series(
            "RRULE:FREQ=WEEKLY",
            "EXDATE;TZID=Europe/Madrid:20261105T090000,20261112T090000",
            "EXDATE:20261119T080000Z",
            "RDATE;TZID=Europe/Madrid:20261121T110000",
        ),
        _ev(
            "SUMMARY:Moved",
            "UID:1",
            "RECURRENCE-ID;TZID=Europe/Madrid:20261126T090000",
            "DTSTART;TZID=Europe/Madrid:20261127T120000",
        ),
        _ev(
            "SUMMARY:S",
            "UID:1",
            "STATUS:CANCELLED",
            "RECURRENCE-ID:20261203T080000Z",
            "DTSTART:20261203T080000Z",
        ),
        _ev("SUMMARY:Other", "UID:2", "DTSTART:20261126T080000Z"),
    )
    assert _starts(text, date(2026, 11, 1), date(2026, 12, 10)) == [
        "11-21 11:00 S",
        "11-26 09:00 Other",
        "11-27 12:00 Moved",
        "12-10 09:00 S",
    ]


def test_all_day_repetitions_and_one_already_in_progress() -> None:
    text = _ics(
        _ev("SUMMARY:Birthday", "DTSTART;VALUE=DATE:19900228", "RRULE:FREQ=YEARLY"),
        _ev(
            "SUMMARY:Trip",
            "DTSTART;VALUE=DATE:20270101",
            "DTEND;VALUE=DATE:20270106",
            "RRULE:FREQ=MONTHLY;COUNT=3",
            "EXDATE;VALUE=DATE:20270101",
        ),
    )
    assert _starts(text, date(2027, 2, 28), date(2027, 3, 1)) == [
        "02-28 00:00 Birthday",
        "03-01 00:00 Trip",
    ]
    assert _starts(text, date(2027, 2, 5), date(2027, 2, 5)) == ["02-01 00:00 Trip"]
    assert _starts(text, date(2027, 1, 1), date(2027, 1, 31)) == []


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=HOURLY",
        "FREQ=WEEKLY;BYHOUR=9",
        "FREQ=WEEKLY;INTERVAL=0",
        "FREQ=WEEKLY;COUNT=x",
        "FREQ=WEEKLY;UNTIL=soon",
        "FREQ=MONTHLY;BYDAY=XX",
        "FREQ=YEARLY;BYMONTH=-1",
        "FREQ=YEARLY;BYDAY=MO",
        "nonsense",
        "",
    ],
)
def test_a_rule_that_is_not_understood_keeps_the_first_date_and_says_so(rule: str) -> None:
    text = _ics(_series(f"RRULE:{rule}"))
    (event,) = parse_events(text, EUROPE)
    assert event.recurring and event.incomplete
    assert _starts(text, date(2026, 9, 1), date(2026, 12, 31)) == ["10-01 09:00 S"]


def test_rules_made_to_keep_the_server_busy_end_soon() -> None:
    old = "DTSTART;VALUE=DATE:00010103"
    rules = (
        "FREQ=DAILY",
        "FREQ=DAILY;COUNT=999999999",
        "FREQ=MONTHLY;BYMONTHDAY=31;BYMONTH=2",
        "FREQ=YEARLY;INTERVAL=999999999999",
        "FREQ=DAILY;INTERVAL=99999999999999999999",
    )
    text = _ics(*(_ev(f"SUMMARY:{n}", old, f"RRULE:{rule}") for n, rule in enumerate(rules)))
    began = time.perf_counter()
    assert _starts(text, date(2026, 12, 1), date(2026, 12, 1)) == ["12-01 00:00 0"]
    _starts(text, date(9999, 12, 30), date(9999, 12, 31))
    _starts(text, date(1, 1, 1), date(1, 1, 3))
    assert time.perf_counter() - began < 2


def test_valarm_inside_vevent_is_ignored() -> None:
    text = _ics(
        _ev(
            "SUMMARY:Real",
            "BEGIN:VALARM",
            "SUMMARY:Alarm",
            "DESCRIPTION:alarm text",
            "END:VALARM",
            "DTSTART:20261210",
        )
    )
    (event,) = parse_events(text, MADRID)
    assert event.title == "Real"
    assert event.description is None


def test_event_without_or_with_bad_dtstart_is_skipped_and_bad_dtend_is_missing() -> None:
    text = _ics(
        _ev("SUMMARY:none"),
        _ev("SUMMARY:bad", "DTSTART:garbage"),
        _ev("SUMMARY:ok", "DTSTART:20261210T090000Z", "DTEND:nonsense"),
    )
    (event,) = parse_events(text, MADRID)
    assert event.title == "ok"
    assert event.end == event.start


def test_garbage_input_never_raises() -> None:
    assert parse_events("", MADRID) == []
    assert parse_events("\x00not an ics\n:::\nEND:VEVENT\nBEGIN:VEVENT\nDTSTART", MADRID) == []


def test_events_keep_file_order() -> None:
    text = _ics(_ev("SUMMARY:2", "DTSTART:20261212"), _ev("SUMMARY:1", "DTSTART:20261201"))
    assert [e.title for e in parse_events(text, MADRID)] == ["2", "1"]


class _Response(io.BytesIO):
    """A readable body usable as a context manager."""


def _patch(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[tuple[str, float]]:
    calls: list[tuple[str, float]] = []

    @contextmanager
    def fake_open(_self: object, url: str, timeout: float) -> Iterator[_Response]:
        calls.append((url, timeout))
        if isinstance(outcome, BaseException):
            raise outcome
        yield outcome

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    return calls


def _assert_clean(error: CalendarError) -> None:
    assert "secret-token" not in str(error)
    assert error.__cause__ is None
    assert error.__suppress_context__ or error.__context__ is None


def test_fetch_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, _Response("BEGIN:VCALENDAR é".encode()))
    assert fetch_ics(URL) == "BEGIN:VCALENDAR é"
    assert calls == [(URL, calendar.TIMEOUT_SECONDS)]


def test_fetch_replaces_invalid_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, _Response(b"ab\xffcd"))
    assert fetch_ics(URL) == "ab�cd"


def test_fetch_refuses_non_https_without_calling(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch(monkeypatch, _Response(b""))
    with pytest.raises(CalendarError) as info:
        fetch_ics("http://calendar.test/secret-token.ics")
    _assert_clean(info.value)
    assert calls == []


def test_fetch_refuses_oversize(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, _Response(b"x" * (calendar.MAX_BYTES + 1)))
    with pytest.raises(CalendarError) as info:
        fetch_ics(URL)
    _assert_clean(info.value)


def test_fetch_accepts_exact_max(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, _Response(b"x" * calendar.MAX_BYTES))
    assert len(fetch_ics(URL)) == calendar.MAX_BYTES


def test_redirect_to_http_is_refused_before_following() -> None:
    handler = calendar._HttpsOnlyRedirect()
    request = urllib.request.Request(URL)
    with pytest.raises(CalendarError) as info:
        handler.redirect_request(
            request, io.BytesIO(), 302, "Found", HTTPMessage(), "http://calendar.test/x.ics"
        )
    _assert_clean(info.value)
    followed = handler.redirect_request(
        request, io.BytesIO(), 302, "Found", HTTPMessage(), "https://calendar.test/y.ics"
    )
    assert followed is not None
    assert followed.full_url == "https://calendar.test/y.ics"


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(f"timed out {URL}"),
        OSError(f"unreachable {URL}"),
        ValueError(URL),
    ],
)
def test_fetch_network_failures_hide_the_url(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    _patch(monkeypatch, failure)
    with pytest.raises(CalendarError) as info:
        fetch_ics(URL)
    _assert_clean(info.value)


def test_fetch_http_error_hides_the_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, urllib.error.HTTPError(URL, 404, "Not Found", Message(), None))
    with pytest.raises(CalendarError) as info:
        fetch_ics(URL)
    _assert_clean(info.value)


@pytest.mark.parametrize(
    ("line", "offset"),
    [
        ("DTSTART:00010101T000000Z", -5),
        ("DTSTART:99991231T233000Z", 1),
        ("DTSTART;VALUE=DATE:99991231", 0),
        ("DTSTART;TZID=Asia/Tokyo:00010101T000000", -5),
    ],
)
def test_out_of_range_dates_skip_the_event_only(line: str, offset: int) -> None:
    zone = timezone(timedelta(hours=offset))
    text = _ics(_ev("SUMMARY:bad", line), _ev("SUMMARY:ok", "DTSTART:20261210"))
    assert [e.title for e in parse_events(text, zone)] == ["ok"]


def test_many_folds_are_fast_to_unfold() -> None:
    folds = 200_000
    text = "BEGIN:VEVENT\nSUMMARY:a\n" + " b\n" * folds + "DTSTART:20261210\nEND:VEVENT\n"
    (event,) = parse_events(text, MADRID)
    assert event.title == "a" + "b" * folds


def test_fetch_installs_the_https_only_redirect_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[Any] = []
    real = urllib.request.build_opener

    def spy(*handlers: Any) -> urllib.request.OpenerDirector:
        built.extend(handlers)
        return real(*handlers)

    monkeypatch.setattr(urllib.request, "build_opener", spy)
    _patch(monkeypatch, _Response(b"ok"))
    fetch_ics(URL)
    assert calendar._HttpsOnlyRedirect in built
