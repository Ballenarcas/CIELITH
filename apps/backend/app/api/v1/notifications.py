from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.deps import CurrentUser, DbDep, Limit, Offset, polling_user
from app.modules.notifications import service
from app.modules.notifications.schemas import (
    NotificationOut,
    NotificationPage,
    NotificationsAllRead,
    NotificationsRead,
)
from app.modules.users.models import User

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=NotificationPage)
def list_notifications(
    user: Annotated[User, Depends(polling_user)], db: DbDep, limit: Limit = 20, offset: Offset = 0
) -> NotificationPage:
    items, total, unread = service.list_notifications(db, user, limit=limit, offset=offset)
    return NotificationPage(
        items=[NotificationOut.model_validate(n) for n in items],
        total=total,
        unread=unread,
        limit=limit,
        offset=offset,
    )


@router.post("/read-all", status_code=204)
def mark_all_read(body: NotificationsAllRead, user: CurrentUser, db: DbDep) -> Response:
    service.mark_all_read(db, user, body.until)
    db.commit()
    return Response(status_code=204)


@router.post("/read", status_code=204)
def mark_read(body: NotificationsRead, user: CurrentUser, db: DbDep) -> Response:
    service.mark_read(db, user, body.ids)
    db.commit()
    return Response(status_code=204)
