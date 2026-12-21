import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.database.session import Base


class AuditEntry(Base):
    """One decision of the agent, chained to the previous entry by its hash. See ADR 0006.

    Rows are only ever added: on PostgreSQL a trigger rejects updates and deletes. No content
    is kept, only who, what and a hash of the arguments, so it can hold no personal data.
    No foreign keys either: deleting a user or a conversation must not touch the log.
    """

    __tablename__ = "audit_log"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    actor: Mapped[str] = mapped_column(String(16))  # assistant or owner
    action: Mapped[str] = mapped_column(String(64))  # a tool name, or undo
    tier: Mapped[str | None] = mapped_column(String(2), default=None)  # null for the owner's own
    provenance: Mapped[str] = mapped_column(String(16))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    outcome: Mapped[str] = mapped_column(String(16))
    entity: Mapped[str | None] = mapped_column(String(16), default=None)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    args_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)
