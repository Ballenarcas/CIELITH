"""The days of a repeating calendar event: the `RRULE` of RFC 5545, with the standard library.

Works for what calendar apps offer: every N days, weeks, months or years, on some days of the
week or of the month, until a date or a number of times. A rule with anything else is refused,
so the caller can say that something may be missing instead of showing wrong days.
"""

import re
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import count

_WEEKDAYS = {name: number for number, name in enumerate(("MO", "TU", "WE", "TH", "FR", "SA", "SU"))}
_FREQUENCIES = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
_BY = {"BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS"}
_KNOWN = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "WKST"} | _BY
# shortcut: a rule with COUNT is counted from its start, up to this many periods (13 years of
# days), so a hostile one cannot keep the server busy; start nearer if a real one goes further.
MAX_PERIODS = 5_000


@dataclass(frozen=True)
class Rule:
    freq: str
    interval: int
    count: int | None
    until: str | None
    # (which one, day of the week): (0, 4) is every Friday, (-1, 4) the last one.
    by_day: tuple[tuple[int, int], ...]
    by_month_day: tuple[int, ...]
    by_month: tuple[int, ...]
    by_set_pos: tuple[int, ...]
    week_start: int


def _numbers(text: str | None, limit: int) -> tuple[int, ...]:
    numbers = tuple(int(part) for part in text.split(",")) if text else ()
    if any(n == 0 or abs(n) > limit for n in numbers):
        raise ValueError("out of range")
    return numbers


def parse_rule(text: str) -> Rule:
    """ValueError if it is malformed or uses something this does not work out."""
    parts = dict(part.upper().split("=", 1) for part in text.strip().strip(";").split(";"))
    if not parts.keys() <= _KNOWN or parts.get("FREQ") not in _FREQUENCIES:
        raise ValueError("unknown rule")
    freq = parts["FREQ"]
    by_day = []
    for day in parts["BYDAY"].split(",") if "BYDAY" in parts else ():
        match = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", day)
        if match is None:
            raise ValueError("unknown day")
        by_day.append((int(match[1] or 0), _WEEKDAYS[match[2]]))
    rule = Rule(
        freq=freq,
        interval=int(parts.get("INTERVAL", 1)),
        count=int(parts["COUNT"]) if "COUNT" in parts else None,
        until=parts.get("UNTIL"),
        by_day=tuple(by_day),
        by_month_day=_numbers(parts.get("BYMONTHDAY"), 31),
        by_month=_numbers(parts.get("BYMONTH"), 12),
        by_set_pos=_numbers(parts.get("BYSETPOS"), 366),
        week_start=_WEEKDAYS[parts.get("WKST", "MO")],
    )
    lowest = min(rule.interval, 1 if rule.count is None else rule.count, *rule.by_month)
    if lowest < 1:
        raise ValueError("out of range")
    numbered = any(which for which, _ in by_day)
    if (
        (freq in ("DAILY", "WEEKLY") and numbered)
        or (freq == "WEEKLY" and rule.by_month_day)
        or (freq == "YEARLY" and by_day and not rule.by_month)
    ):
        raise ValueError("unknown rule")
    return rule


def _in_month(rule: Rule, year: int, month: int, default: int) -> list[date]:
    """The days of one month that the rule names, or the day the event started on."""
    length = monthrange(year, month)[1]
    days = set(range(1, length + 1))
    if rule.by_month_day:
        days &= {n if n > 0 else length + 1 + n for n in rule.by_month_day}
    if rule.by_day:
        first = date(year, month, 1).weekday()
        named: set[int] = set()
        for which, weekday in rule.by_day:
            same = list(range(1 + (weekday - first) % 7, length + 1, 7))
            if which == 0:
                named.update(same)
            elif abs(which) <= len(same):
                named.add(same[which - 1 if which > 0 else which])
        days &= named
    if not rule.by_month_day and not rule.by_day:
        days &= {default}
    return [date(year, month, day) for day in sorted(days)]


def _period(rule: Rule, start: date, step: int) -> tuple[date, list[date]]:
    """When the period number `step` begins and the days the rule names in it, in order."""
    jump = step * rule.interval
    if rule.freq == "DAILY":
        begin = start + timedelta(days=jump)
        length = monthrange(begin.year, begin.month)[1]
        fits = (
            (not rule.by_day or begin.weekday() in {weekday for _, weekday in rule.by_day})
            and (not rule.by_month or begin.month in rule.by_month)
            and (
                not rule.by_month_day
                or begin.day in rule.by_month_day
                or begin.day - length - 1 in rule.by_month_day
            )
        )
        days = [begin] if fits else []
    elif rule.freq == "WEEKLY":
        begin = start + timedelta(days=7 * jump - (start.weekday() - rule.week_start) % 7)
        weekdays = {weekday for _, weekday in rule.by_day} or {start.weekday()}
        week = (begin + timedelta(days=n) for n in range(7))
        days = [
            day
            for day in week
            if day.weekday() in weekdays and (not rule.by_month or day.month in rule.by_month)
        ]
    elif rule.freq == "MONTHLY":
        year, month = divmod(start.year * 12 + start.month - 1 + jump, 12)
        begin = date(year, month + 1, 1)
        named = not rule.by_month or begin.month in rule.by_month
        days = _in_month(rule, year, month + 1, start.day) if named else []
    else:
        begin = date(start.year + jump, 1, 1)
        months = rule.by_month or (range(1, 13) if rule.by_month_day else (start.month,))
        days = [
            day for month in sorted(months) for day in _in_month(rule, begin.year, month, start.day)
        ]
    if rule.by_set_pos:
        size = len(days)
        kept = {n - 1 if n > 0 else size + n for n in rule.by_set_pos}
        days = [day for position, day in enumerate(days) if position in kept]
    return begin, days


def _periods_before(rule: Rule, start: date, first: date) -> int:
    """How many whole periods can be skipped to begin near `first`."""
    if first <= start:
        return 0
    passed = {
        "DAILY": (first - start).days,
        "WEEKLY": (first - start).days // 7,
        "MONTHLY": (first.year - start.year) * 12 + first.month - start.month,
        "YEARLY": first.year - start.year,
    }[rule.freq]
    return passed // rule.interval


def days(rule: Rule, start: date, first: date, last: date) -> Iterator[date]:
    """The days from `first` to `last`, both included, on which the event happens.

    `until` is for the caller, who knows the time and the zone of the event.
    """
    seen = 0
    steps = range(MAX_PERIODS) if rule.count else count(_periods_before(rule, start, first))
    for step in steps:
        try:
            begin, named = _period(rule, start, step)
        except (OverflowError, ValueError):
            return  # past the last year there is
        if begin > last:
            return
        for day in named:
            if day < start:
                continue
            seen += 1
            if day > last or (rule.count is not None and seen > rule.count):
                return
            if day >= first:
                yield day
