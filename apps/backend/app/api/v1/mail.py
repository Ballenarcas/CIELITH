import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbDep, Limit, Offset
from app.core.schemas import Page
from app.modules.mail import service
from app.modules.mail.schemas import Category, EmailDetailOut, EmailOut, MailStatusOut

router = APIRouter(prefix="/mail", tags=["mail"])


@router.get("/status", response_model=MailStatusOut)
def mail_status(user: CurrentUser, db: DbDep) -> MailStatusOut:
    mailbox = service.current_mailbox(db, user)
    if mailbox is None:
        return MailStatusOut(set_up=False)
    return MailStatusOut.model_validate(
        {"set_up": True, "checked_at": mailbox.checked_at, "last_error": mailbox.last_error}
    )


@router.get("/emails", response_model=Page[EmailOut])
def list_emails(
    user: CurrentUser,
    db: DbDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    category: Category | None = None,
    bulk: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[EmailOut]:
    items, total = service.list_emails(
        db,
        user,
        search=q.strip() if q else None,
        category=category,
        bulk=bulk,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[EmailOut.model_validate(e) for e in items], total=total, limit=limit, offset=offset
    )


@router.get("/emails/{email_id}", response_model=EmailDetailOut)
def get_email(email_id: uuid.UUID, user: CurrentUser, db: DbDep) -> EmailDetailOut:
    return EmailDetailOut.model_validate(service.get_email(db, user, email_id))
