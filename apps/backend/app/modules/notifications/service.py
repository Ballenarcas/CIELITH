import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.notifications.models import Notification
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner


def notify(
    db: Session, user_id: uuid.UUID, *, kind: str, text: str, link: str | None = None
) -> Notification:
    notification = Notification(user_id=user_id, kind=kind, text=text, link=link)
    db.add(notification)
    db.flush()
    return notification


def list_notifications(
    db: Session, user: User, *, limit: int, offset: int
) -> tuple[list[Notification], int, int]:
    """One page of the user's notices (unread first, then newest), the total and the unread."""
    stmt = scope_to_owner(select(Notification), Notification.user_id, user)
    total, unread = db.execute(
        scope_to_owner(
            # count(column) skips nulls, so total - read is what is left to read.
            select(func.count(), func.count() - func.count(Notification.read_at)),
            Notification.user_id,
            user,
        )
    ).one()
    page = (
        stmt.order_by(
            Notification.read_at.is_not(None),
            Notification.created_at.desc(),
            Notification.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(page)), total, unread


def mark_all_read(db: Session, user: User, until: datetime) -> None:
    """Those that existed at `until`: one that has just arrived has not been seen."""
    db.execute(
        update(Notification)
        .where(
            Notification.user_id == user.id,
            Notification.created_at <= until,
            Notification.read_at.is_(None),
        )
        .values(read_at=utcnow())
    )


def mark_read(db: Session, user: User, ids: Sequence[uuid.UUID]) -> None:
    """Mark the user's own notices among `ids`; any other id is ignored."""
    db.execute(
        update(Notification)
        .where(
            Notification.user_id == user.id,
            Notification.id.in_(ids),
            Notification.read_at.is_(None),
        )
        .values(read_at=utcnow())
    )
