from datetime import UTC, datetime, time, timedelta

from app.core.time import user_zone


def quiet_until(now: datetime, timezone: str, start: time, end: time) -> datetime | None:
    """When the quiet hours in progress end, or None outside them.

    They follow the wall clock, so they can be an hour longer or shorter on the night the
    clocks change.
    """
    zone, _ = user_zone(timezone)
    local = now.astimezone(zone)
    clock = local.time()
    quiet = start <= clock < end if start < end else clock >= start or clock < end
    if not quiet:
        return None
    day = local.date() if clock < end else local.date() + timedelta(days=1)
    # `fold`: in an hour that happens twice, the end belongs to the same pass as `now`.
    # Otherwise it could be in the past.
    return datetime.combine(day, end, zone).replace(fold=local.fold).astimezone(UTC)
