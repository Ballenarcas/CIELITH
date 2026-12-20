import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base

TEXT_MAX_LENGTH = 200


class Reminder(Base):
    """Something to tell the user at a time they chose. A job delivers it."""

    __tablename__ = "reminders"
    __table_args__ = (Index("ix_reminders_user_id_remind_at", "user_id", "remind_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(String(TEXT_MAX_LENGTH))
    remind_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set together with the notice; null while the reminder is pending.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
