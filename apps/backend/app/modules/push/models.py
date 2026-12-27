import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base


class PushDevice(Base):
    """A browser where the owner turned notifications on, and where to reach it (ADR 0013).

    It belongs to the session that turned them on: signing out deletes it. A session that only
    expired leaves it without one, or nothing would arrive until the owner signs in again there.
    """

    __tablename__ = "push_devices"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sessions.id", ondelete="SET NULL"), unique=True
    )
    endpoint: Mapped[str] = mapped_column(String(2048), unique=True)
    # What the browser gives to encrypt for it: its public key and a value that only it knows.
    p256dh: Mapped[str] = mapped_column(String(87))
    auth: Mapped[str] = mapped_column(String(22))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
