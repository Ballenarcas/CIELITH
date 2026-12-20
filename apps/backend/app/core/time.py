from datetime import UTC, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utcnow() -> datetime:
    return datetime.now(UTC)


def user_zone(timezone_name: str) -> tuple[tzinfo, str]:
    """The user's time zone and its name; an unknown zone falls back to UTC and says so."""
    try:
        return ZoneInfo(timezone_name), timezone_name
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return UTC, "UTC"
