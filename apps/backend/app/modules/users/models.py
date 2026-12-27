import uuid
from datetime import datetime, time

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Time,
    Uuid,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base

DEFAULT_LOCALE = "es-ES"
DEFAULT_TIMEZONE = "Europe/Madrid"
EVENT_NOTICE_MINUTES = 15


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Stored lower-cased and trimmed, so the unique constraint is case-insensitive.
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class UserSettings(Base):
    """Per-user configuration. One row per user, created lazily with defaults."""

    __tablename__ = "user_settings"
    __table_args__ = (
        CheckConstraint(
            "(quiet_start IS NULL) = (quiet_end IS NULL) AND quiet_start <> quiet_end",
            name="quiet_hours",
        ),
        CheckConstraint("event_notice_minutes > 0", name="event_notice"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    timezone: Mapped[str] = mapped_column(
        String(64), default=DEFAULT_TIMEZONE, server_default=DEFAULT_TIMEZONE
    )
    locale: Mapped[str] = mapped_column(
        String(16), default=DEFAULT_LOCALE, server_default=DEFAULT_LOCALE
    )
    # Local times in `timezone`; an end before the start is on the next day. Null: off.
    quiet_start: Mapped[time | None] = mapped_column(Time, default=None)
    quiet_end: Mapped[time | None] = mapped_column(Time, default=None)
    # Local time of the daily briefing, and when the next one is due. Null: off.
    briefing_at: Mapped[time | None] = mapped_column(Time, default=None)
    briefing_next: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # How long before an event of the calendar to tell the owner. Null: off.
    event_notice_minutes: Mapped[int | None] = mapped_column(
        Integer, default=EVENT_NOTICE_MINUTES, server_default=str(EVENT_NOTICE_MINUTES)
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
