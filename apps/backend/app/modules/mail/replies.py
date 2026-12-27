"""Send the reply the owner approved, exactly as they saw it and at most once. See ADR 0012.

The owner approves in the API; only the mail process, which has the password, sends. It
commits `sending` before it talks to the server, so whatever happens afterwards can never
start a second attempt: an unknown outcome is left for the owner to check.
"""

import uuid
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any, Literal, NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.mail import files, service, smtp
from app.modules.mail.errors import (
    BadRecipientError,
    NoDraftError,
    ReplyChangedError,
    SendingOffError,
)
from app.modules.mail.models import APPROVAL_TTL, Draft, DraftFile, Email, Mailbox, Reply
from app.modules.mail.parsing import one_line
from app.modules.push import service as push
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

ACTION = "send_email"  # its name in the audit log
_OUTCOMES = {"sent": "executed", "failed": "failed", "review": "unknown"}


class Preview(NamedTuple):
    """All that will be sent. `args_hash` covers it, so what is sent is what was seen."""

    sender: str
    recipient: str
    subject: str
    text: str
    files: list[dict[str, Any]]  # as `Reply.files`
    args_hash: str


def list_replies(db: Session, user: User, email_id: uuid.UUID) -> list[Reply]:
    """Those already approved for an email, newest first."""
    return list(
        db.scalars(
            scope_to_owner(select(Reply), Reply.user_id, user)
            .where(Reply.email_id == email_id)
            .order_by(Reply.created_at.desc(), Reply.id)
        )
    )


def preview(db: Session, user: User, email_id: uuid.UUID) -> Preview:
    """What approving would send. No model and no request chooses the recipient or subject."""
    email = service.get_email(db, user, email_id)
    draft = service.get_draft(db, user, email_id)
    if draft is None:
        raise NoDraftError()
    sender = service.sender_for(db, user, email)
    if sender is None:
        raise SendingOffError()
    recipient = email.reply_to or email.from_address
    if not smtp.is_address(recipient):
        raise BadRecipientError()
    subject = email.subject
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}".strip()
    attached = [
        {"id": str(file.id), "name": file.name, "size": file.size, "sha256": file.sha256}
        for file in files.list_files(db, user, email_id)
    ]
    previous = service.latest_reply(db, email_id)
    args = {
        "email_id": str(email_id),
        "from": sender,
        "to": recipient,
        "subject": subject,
        "text": draft.text,
        "files": attached,
        # So the same words need a new approval after every attempt.
        "after": str(previous.id) if previous else None,
    }
    return Preview(sender, recipient, subject, draft.text, attached, audit.digest(args))


def _log(db: Session, reply: Reply, *, actor: str, outcome: str) -> None:
    _record(db, reply.user_id, reply.email_id, reply.args_hash, actor, outcome, reply.id)


def _record(
    db: Session,
    user_id: uuid.UUID,
    email_id: uuid.UUID,
    args_hash: str,
    actor: str,
    outcome: str,
    approval_id: uuid.UUID | None = None,
) -> None:
    audit.record(
        db,
        user_id,
        actor=actor,
        action=ACTION,
        tier="L2",
        provenance="email",
        outcome=outcome,
        entity="email",
        entity_id=email_id,
        args_hash=args_hash,
        approval_id=approval_id,
    )


def approve(db: Session, user: User, email_id: uuid.UUID, args_hash: str) -> Reply:
    """Queue the current draft if it is still what the owner saw. Flushes; the caller commits.

    A hash that does not match is logged first: the caller commits that too.
    """
    audit.lock(db)
    service.lock_email(db, user, email_id)
    previous = service.latest_reply(db, email_id)
    if previous is not None:
        _settle(db, previous.id)  # one that nobody sent in time gives way
    service.check_not_sending(db, email_id)
    seen = preview(db, user, email_id)
    if args_hash != seen.args_hash:
        _record(db, user.id, email_id, args_hash, "owner", "blocked")
        raise ReplyChangedError()
    now = utcnow()
    reply = Reply(
        user_id=user.id,
        email_id=email_id,
        sender=seen.sender,
        recipient=seen.recipient,
        subject=seen.subject,
        text=seen.text,
        files=seen.files,
        args_hash=seen.args_hash,
        message_id=make_msgid(domain=seen.sender.rpartition("@")[2]),
        created_at=now,
        updated_at=now,
    )
    db.add(reply)
    db.flush()
    _log(db, reply, actor="owner", outcome="approved")
    return reply


def _content(db: Session, reply: Reply) -> list[tuple[str, bytes]] | None:
    """The files that were approved; None unless all of them are still there, unchanged."""
    found = []
    for approved in reply.files:
        file = db.get(DraftFile, uuid.UUID(approved["id"]))
        if file is None or files.digest(file.content) != approved["sha256"]:
            return None
        found.append((approved["name"], file.content))
    return found


def claim(db: Session, owner: User, account: str) -> tuple[uuid.UUID, EmailMessage | None] | None:
    """Take the oldest approved reply. The caller must commit before it sends.

    Without a message, its files are not those approved: the caller must end it as failed.
    """
    reply = db.scalar(
        select(Reply)
        .join(Email, Email.id == Reply.email_id)
        .join(Mailbox, Mailbox.id == Email.mailbox_id)
        .where(
            Mailbox.user_id == owner.id,
            Mailbox.account == account,
            Reply.status == "approved",
            Reply.updated_at > utcnow() - APPROVAL_TTL,
        )
        .order_by(Reply.created_at)
        .limit(1)
        .with_for_update(of=Reply, skip_locked=True)
    )
    if reply is None:
        return None
    reply.status = "sending"
    reply.updated_at = utcnow()
    db.flush()
    content = _content(db, reply)
    if content is None:
        return reply.id, None
    email = db.get_one(Email, reply.email_id)
    message = smtp.compose(
        sender=reply.sender,
        sender_name=one_line(owner.display_name),
        recipient=reply.recipient,
        subject=reply.subject,
        text=reply.text or "",
        message_id=reply.message_id,
        date=utcnow(),
        answered=[*email.reference_ids.split(), email.message_id],
        files=content,
    )
    return reply.id, message


def _locked(db: Session, reply_id: uuid.UUID) -> Reply:
    """In the order `approve` locks, so the two never deadlock."""
    audit.lock(db)
    reply = db.get_one(Reply, reply_id)
    db.execute(select(Email.id).where(Email.id == reply.email_id).with_for_update())
    db.refresh(reply, with_for_update=True)
    return reply


def _end(db: Session, reply: Reply, status: str, error: str | None) -> None:
    reply.status, reply.error, reply.updated_at = status, error, utcnow()
    _log(db, reply, actor="assistant", outcome=_OUTCOMES[status])
    to = reply.recipient[:150]
    link = f"/mail/{reply.email_id}"
    if status == "sent":
        draft = db.scalar(select(Draft).where(Draft.email_id == reply.email_id))
        if draft is not None and draft.text == reply.text:
            db.delete(draft)
        sent = [uuid.UUID(file["id"]) for file in reply.files]
        db.execute(delete(DraftFile).where(DraftFile.id.in_(sent)))
    elif status == "failed":
        text = f"Your reply to {to} was not sent. Open the email to see why."
        push.report_problem(db, reply.user_id, kind=service.NOTICE_KIND, text=text, link=link)
    else:
        text = (
            f"Your reply to {to} may or may not have been sent. Look in the Sent folder of "
            "your mailbox, or ask them, before you send it again."
        )
        push.report_problem(db, reply.user_id, kind=service.NOTICE_KIND, text=text, link=link)
    db.flush()


def finish(
    db: Session,
    reply_id: uuid.UUID,
    status: Literal["sent", "failed", "review"],
    error: str | None = None,
) -> None:
    """Record how the attempt ended and tell the owner if it did not go well. Flushes.

    If it took so long that it was already left for review, the real outcome still counts.
    """
    reply = _locked(db, reply_id)
    if reply.status in ("sending", "review") and reply.status != status:
        _end(db, reply, status, error)


def _settle(db: Session, reply_id: uuid.UUID) -> None:
    """Write down that its time ran out, if it did."""
    reply = _locked(db, reply_id)
    status, error = reply.state
    if status != reply.status:
        _end(db, reply, status, error)


def close_overdue(db: Session) -> None:
    """Settle what no process finished: never sent in time, or stopped while sending."""
    active = select(Reply).where(Reply.status.in_(("approved", "sending")))
    for reply in db.scalars(active).all():
        if reply.state[0] != reply.status:
            _settle(db, reply.id)
