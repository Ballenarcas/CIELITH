import uuid
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app.ai.background import BackgroundModel
from app.ai.mail_writer import write_draft
from app.ai.orchestrator import SessionOpener, check_request_rate, count_request
from app.ai.pricing import Catalog
from app.ai.providers.registry import ProviderRegistry, get_provider_registry
from app.api.deps import CurrentUser, DbDep, Limit, Offset, SettingsDep, get_catalog
from app.core.schemas import Page
from app.database.session import get_session_opener
from app.modules.mail import files, replies, service
from app.modules.mail.errors import FilesTooLargeError, ReplyChangedError
from app.modules.mail.models import Mailbox, Reply
from app.modules.mail.schemas import (
    Category,
    DraftAsk,
    DraftFileOut,
    DraftIn,
    DraftOut,
    EmailDetailOut,
    EmailOut,
    ImportAsk,
    MailStatusOut,
    ReplyConfirm,
    ReplyOut,
    ReplyPreviewOut,
)

router = APIRouter(prefix="/mail", tags=["mail"])


def _status_out(mailbox: Mailbox) -> MailStatusOut:
    return MailStatusOut.model_validate(
        {
            "set_up": True,
            "checked_at": mailbox.checked_at,
            "last_error": mailbox.last_error,
            "sorting_error": mailbox.sorting_error,
            "stopped": service.has_stopped(mailbox),
            "importing": mailbox.import_days is not None,
            "import_count": mailbox.import_count,
            "import_capped": mailbox.import_capped,
        }
    )


@router.get("/status", response_model=MailStatusOut)
def mail_status(user: CurrentUser, db: DbDep) -> MailStatusOut:
    mailbox = service.current_mailbox(db, user)
    return MailStatusOut(set_up=False) if mailbox is None else _status_out(mailbox)


@router.post("/import", response_model=MailStatusOut, status_code=202)
def import_older(body: ImportAsk, user: CurrentUser, db: DbDep) -> MailStatusOut:
    """Ask for the email from before the mailbox was connected. The mail process brings it."""
    mailbox = service.ask_import(db, user, body.days)
    db.commit()
    return _status_out(mailbox)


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


def _reply_out(reply: Reply) -> ReplyOut:
    status, error = reply.state
    return ReplyOut.model_validate(
        {
            "id": reply.id,
            "recipient": reply.recipient,
            "subject": reply.subject,
            "text": reply.text,
            "files": reply.files,
            "status": status,
            "error": error,
            "created_at": reply.created_at,
            "updated_at": reply.updated_at,
        }
    )


@router.get("/emails/{email_id}", response_model=EmailDetailOut)
def get_email(email_id: uuid.UUID, user: CurrentUser, db: DbDep) -> EmailDetailOut:
    email = service.get_email(db, user, email_id)
    out = EmailDetailOut.model_validate(email)
    draft = service.get_draft(db, user, email_id)
    out.draft = DraftOut.model_validate(draft) if draft is not None else None
    out.files = [DraftFileOut.model_validate(f) for f in files.list_files(db, user, email_id)]
    out.can_send = service.sender_for(db, user, email) is not None
    out.replies = [_reply_out(reply) for reply in replies.list_replies(db, user, email_id)]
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


@router.post("/emails/{email_id}/files", response_model=DraftFileOut, status_code=201)
async def add_file(
    email_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: DbDep,
    x_file_name: Annotated[str, Header(max_length=3_000)],
) -> DraftFileOut:
    """Attach a file to the reply. The body is its content and the header its name, encoded
    like in a URL. It is not in the URL because those are written to the access log."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > files.MAX_BYTES:
            raise FilesTooLargeError(files.MAX_BYTES)

    def save() -> DraftFileOut:
        file = files.add_file(db, user, email_id, unquote(x_file_name), bytes(content))
        db.commit()
        return DraftFileOut.model_validate(file)

    return await run_in_threadpool(save)


@router.delete("/emails/{email_id}/files/{file_id}", status_code=204)
def remove_file(email_id: uuid.UUID, file_id: uuid.UUID, user: CurrentUser, db: DbDep) -> Response:
    files.remove_file(db, user, email_id, file_id)
    db.commit()
    return Response(status_code=204)


@router.get("/emails/{email_id}/reply", response_model=ReplyPreviewOut)
def preview_reply(email_id: uuid.UUID, user: CurrentUser, db: DbDep) -> ReplyPreviewOut:
    """Exactly what would be sent if the owner approves it."""
    return ReplyPreviewOut.model_validate(replies.preview(db, user, email_id))


@router.post("/emails/{email_id}/reply", response_model=ReplyOut, status_code=202)
def approve_reply(
    email_id: uuid.UUID, body: ReplyConfirm, user: CurrentUser, db: DbDep
) -> ReplyOut:
    """The owner approves what they were shown. The mail process sends it."""
    try:
        reply = replies.approve(db, user, email_id, body.args_hash)
    except ReplyChangedError:
        db.commit()  # keeps the entry in the audit log
        raise
    db.commit()
    return _reply_out(reply)
