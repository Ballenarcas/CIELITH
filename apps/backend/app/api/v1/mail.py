import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.ai.background import BackgroundModel
from app.ai.mail_writer import write_draft
from app.ai.orchestrator import SessionOpener, check_request_rate, count_request
from app.ai.pricing import Catalog
from app.ai.providers.registry import ProviderRegistry, get_provider_registry
from app.api.deps import CurrentUser, DbDep, Limit, Offset, SettingsDep, get_catalog
from app.core.schemas import Page
from app.database.session import get_session_opener
from app.modules.mail import service
from app.modules.mail.schemas import (
    Category,
    DraftAsk,
    DraftIn,
    DraftOut,
    EmailDetailOut,
    EmailOut,
    MailStatusOut,
)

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
    out = EmailDetailOut.model_validate(service.get_email(db, user, email_id))
    draft = service.get_draft(db, user, email_id)
    out.draft = DraftOut.model_validate(draft) if draft is not None else None
    return out


@router.post("/emails/{email_id}/draft", response_model=DraftOut)
async def ask_for_draft(
    email_id: uuid.UUID,
    body: DraftAsk,
    user: CurrentUser,
    db: DbDep,
    config: SettingsDep,
    registry: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    catalog: Annotated[Catalog, Depends(get_catalog)],
    open_session: Annotated[SessionOpener, Depends(get_session_opener)],
) -> DraftOut:
    """Have the model chosen for email write the reply. It replaces the current draft."""
    check_request_rate(user.id)
    count_request(user.id)
    model = BackgroundModel(
        open_session, config=config, registry=registry, load_catalog=lambda: catalog
    )
    draft = await write_draft(
        db, user, email_id, body.instructions, model=model, open_session=open_session
    )
    return DraftOut.model_validate(draft)


@router.put("/emails/{email_id}/draft", response_model=DraftOut)
def save_draft(email_id: uuid.UUID, body: DraftIn, user: CurrentUser, db: DbDep) -> DraftOut:
    draft = service.save_draft(db, user, email_id, body.text)
    db.commit()
    return DraftOut.model_validate(draft)


@router.delete("/emails/{email_id}/draft", status_code=204)
def delete_draft(email_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    service.delete_draft(db, user, email_id)
    db.commit()
    return Response(status_code=204)
