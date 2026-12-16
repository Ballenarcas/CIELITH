"""Pydantic building blocks shared by every module's schemas."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, PlainSerializer


def _to_utc(value: datetime) -> datetime:
    # Always emit UTC: PostgreSQL returns the session time zone, SQLite drops it.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


UtcDatetime = Annotated[datetime, PlainSerializer(_to_utc)]


def blank_to_none(value: str | None) -> str | None:
    return value or None


def reject_null(value: object) -> object:
    """For partial updates: defaults are not validated, so this only rejects an explicit null."""
    if value is None:
        raise ValueError("Cannot be null.")
    return value


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int
