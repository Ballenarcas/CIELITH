import uuid

from fastapi import APIRouter, Response

from app.api.deps import CurrentUser, DbDep, Limit
from app.core.schemas import Page
from app.modules.reminders import service
from app.modules.reminders.schemas import ReminderCreate, ReminderOut

router = APIRouter(prefix="/reminders", tags=["reminders"])


@router.get("", response_model=Page[ReminderOut])
def list_reminders(user: CurrentUser, db: DbDep, limit: Limit = 50) -> Page[ReminderOut]:
    """Those that have not been delivered, soonest first."""
    items, total = service.list_pending(db, user, limit=limit)
    out = [ReminderOut.model_validate(reminder) for reminder in items]
    return Page(items=out, total=total, limit=limit, offset=0)


@router.post("", response_model=ReminderOut, status_code=201)
def create_reminder(body: ReminderCreate, user: CurrentUser, db: DbDep) -> ReminderOut:
    reminder = service.create_at(db, user, text=body.text, local=body.at)
    db.commit()
    return ReminderOut.model_validate(reminder)


@router.delete("/{reminder_id}", status_code=204)
def delete_reminder(reminder_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    service.delete_reminder(db, user, reminder_id)
    db.commit()
    return Response(status_code=204)
