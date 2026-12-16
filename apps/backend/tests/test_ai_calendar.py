"""Tests for the iCalendar fetcher and parser. No network, fake URLs only."""

import io
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPMessage
from typing import Any

import pytest

from app.ai import calendar
from app.ai.calendar import CalendarError, fetch_ics, parse_events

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
