import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session, defer

from app.core.time import as_utc, utcnow
from app.database.query import contains
from app.modules.events.models import Job
from app.modules.events.service import enqueue
from app.modules.mail.errors import (
    EmailNotFoundError,
    ImportInProgressError,
    NoMailboxError,
    ReplyInProgressError,
)
from app.modules.mail.imap import Fetched, Inbox, MailError
from app.modules.mail.models import Draft, DraftFile, Email, Mailbox, Reply
from app.modules.mail.parsing import parse
from app.modules.notifications.service import notify
from app.modules.push import service as push
from app.modules.users.models import User
from app.modules.users.service import normalize_email, scope_to_owner

logger = logging.getLogger(__name__)

SessionOpener = Callable[[], AbstractContextManager[Session]]

NOTICE_KIND = "mail"
JOB_KIND = "mail_notice"
TEXT_KEPT = timedelta(days=30)
# Older email is not sorted: a model chosen today must not announce last week's.
SORTED_WITHIN = timedelta(days=2)
SORTING_MAY_PASS = timedelta(hours=1)
# Three checks of `app.mail_worker` in a row that did not happen.
STOPPED_AFTER = timedelta(minutes=15)
# In one import. Asking again brings the next ones.
IMPORT_MAX = 500


class Position(NamedTuple):
    mailbox_id: uuid.UUID
    uid_validity: int | None
    last_uid: int | None


def get_owner(db: Session, email: str) -> User | None:
    user: User | None = db.scalar(
        select(User).where(User.email == normalize_email(email), User.is_active)
    )
    return user


def _position(
    db: Session, owner_email: str, account: str, send_from: str | None
) -> Position | None:
    """Where to continue reading; None if the owner's account does not exist."""
    user = get_owner(db, owner_email)
    if user is None:
        return None
    mailbox = db.scalar(
        select(Mailbox).where(Mailbox.user_id == user.id, Mailbox.account == account)
    )
    if mailbox is None:
        mailbox = Mailbox(user_id=user.id, account=account)
        db.add(mailbox)
    mailbox.send_from = send_from
    db.flush()
    return Position(mailbox.id, mailbox.uid_validity, mailbox.last_uid)


def _locked(db: Session, mailbox_id: uuid.UUID) -> Mailbox:
    return db.scalars(select(Mailbox).where(Mailbox.id == mailbox_id).with_for_update()).one()


def _start(db: Session, mailbox_id: uuid.UUID, uid_validity: int, last_uid: int) -> None:
    """Begin after the newest message: older email is not imported."""
    mailbox = _locked(db, mailbox_id)
    if mailbox.uid_validity not in (None, uid_validity):
        text = (
            "The mail server renumbered your inbox. Email that arrived since the last check "
            "may be missing here: look at your mailbox."
        )
        push.report_problem(db, mailbox.user_id, kind=NOTICE_KIND, text=text, link="/mail")
    mailbox.uid_validity = uid_validity
    mailbox.last_uid = last_uid


def store(
    db: Session, mailbox_id: uuid.UUID, uid_validity: int, uid: int, fetched: Fetched | None
) -> bool:
    """Save one message and move past it, together. False if there was nothing to save."""
    mailbox = _locked(db, mailbox_id)
    if mailbox.uid_validity != uid_validity or (mailbox.last_uid or 0) >= uid:
        return False  # another process got here first
    mailbox.last_uid = uid
    if fetched is None:
        return False
    db.add(_email(mailbox, uid_validity, uid, fetched))
    db.flush()
    return True


def _email(mailbox: Mailbox, uid_validity: int, uid: int, fetched: Fetched) -> Email:
    parsed = parse(fetched.raw, truncated=fetched.truncated)
    return Email(
        user_id=mailbox.user_id,
        mailbox_id=mailbox.id,
        uid_validity=uid_validity,
        uid=uid,
        received_at=fetched.received_at,
        from_name=parsed.from_name,
        from_address=parsed.from_address,
        reply_to=parsed.reply_to,
        subject=parsed.subject,
        message_id=parsed.message_id,
        reference_ids=parsed.reference_ids,
        text=parsed.text,
        truncated=parsed.truncated,
        attachments=list(parsed.attachments),
        bulk=parsed.bulk,
    )


def ask_import(db: Session, user: User, days: int) -> Mailbox:
    """Leave the request for the mail process, the only one with the password. See ADR 0015."""
    mailbox = current_mailbox(db, user)
    if mailbox is None:
        raise NoMailboxError()
    db.refresh(mailbox, with_for_update=True)
    if mailbox.import_days is not None:
        raise ImportInProgressError()
    mailbox.import_days, mailbox.import_count, mailbox.import_capped = days, 0, False
    db.flush()
    return mailbox


def import_waiting(db: Session, owner_email: str, account: str) -> bool:
    owner = get_owner(db, owner_email)
    return owner is not None and bool(
        db.scalar(
            select(Mailbox.import_days).where(
                Mailbox.user_id == owner.id, Mailbox.account == account
            )
        )
    )


def store_older(
    db: Session, mailbox_id: uuid.UUID, uid_validity: int, uid: int, fetched: Fetched | None
) -> None:
    """Save one from before the reading started, once. The position does not move."""
    mailbox = _locked(db, mailbox_id)
    if mailbox.uid_validity != uid_validity or fetched is None:
        return
    email = _email(mailbox, uid_validity, uid, fetched)
    email.imported = True
    same_number = and_(Email.uid_validity == uid_validity, Email.uid == uid)
    # If the server renumbered the inbox, the same message now has another number.
    same_message = and_(
        Email.uid_validity != uid_validity,
        Email.received_at == email.received_at,
        Email.message_id == email.message_id,
        Email.from_address == email.from_address,
        Email.subject == email.subject,
    )
    known = select(Email.id).where(Email.mailbox_id == mailbox.id, or_(same_number, same_message))
    if db.scalar(known.limit(1)) is not None:
        return
    db.add(email)
    mailbox.import_count = (mailbox.import_count or 0) + 1
    db.flush()


def _import_older(
    open_session: SessionOpener,
    mailbox_id: uuid.UUID,
    inbox: Inbox,
    stopping: Callable[[], bool],
) -> None:
    """What the owner asked for, newest first. If it stops half way, the next check goes on."""
    with open_session() as db:
        mailbox = db.get_one(Mailbox, mailbox_id)
        days, last_uid = mailbox.import_days, mailbox.last_uid or 0
        stored = set(
            db.scalars(
                select(Email.uid).where(
                    Email.mailbox_id == mailbox_id, Email.uid_validity == inbox.uid_validity
                )
            )
        )
    if days is None:
        return
    found = inbox.uids_since((utcnow() - timedelta(days=days)).date())
    # What is above the position is new email: the next check reads it.
    missing = [uid for uid in reversed(found) if uid <= last_uid and uid not in stored]
    for uid in missing[:IMPORT_MAX]:
        if stopping():
            return
        fetched = inbox.fetch(uid)
        with open_session() as db:
            store_older(db, mailbox_id, inbox.uid_validity, uid, fetched)
            db.commit()
    with open_session() as db:
        mailbox = _locked(db, mailbox_id)
        mailbox.import_days = None
        mailbox.import_capped = len(missing) > IMPORT_MAX
        logger.info("Mail: %d older imported", mailbox.import_count or 0)
        db.commit()


def _finish(db: Session, mailbox_id: uuid.UUID, error: str | None) -> None:
    mailbox = _locked(db, mailbox_id)
    if error == "auth" and mailbox.last_error != "auth":
        text = (
            "Your mail server rejected the user name or the password, so no email is being "
            "read. Check the MAIL_ variables in .env."
        )
        push.report_problem(db, mailbox.user_id, kind=NOTICE_KIND, text=text, link="/mail")
    mailbox.last_error = error
    if error is None:
        mailbox.checked_at = utcnow()


def check(
    open_session: SessionOpener,
    connect: Callable[[], AbstractContextManager[Inbox]],
    *,
    owner_email: str,
    account: str,
    send_from: str | None = None,
    stopping: Callable[[], bool] = lambda: False,
) -> str | None:
    """Store the messages that arrived since the last check. Returns `Mailbox.last_error`.

    Each one is committed with the new position, so a crash neither loses nor repeats any.
    """
    with open_session() as db:
        position = _position(db, owner_email, account, send_from)
        db.commit()
    if position is None:
        logger.warning("Mail: there is no active account with the email in MAIL_USER_EMAIL")
        return None
    stored = 0
    error: str | None = None
    try:
        with connect() as inbox:
            if position.last_uid is None or position.uid_validity != inbox.uid_validity:
                with open_session() as db:
                    _start(db, position.mailbox_id, inbox.uid_validity, inbox.last_uid)
                    db.commit()
                logger.info("Mail: connected, reading what arrives from now on")
            else:
                for uid in inbox.new_uids(position.last_uid):
                    fetched = inbox.fetch(uid)
                    with open_session() as db:
                        stored += store(db, position.mailbox_id, inbox.uid_validity, uid, fetched)
                        db.commit()
            _import_older(open_session, position.mailbox_id, inbox, stopping)
    except MailError as failure:
        error = failure.kind
        logger.warning("Mail: the inbox could not be read (%s)", error)
    with open_session() as db:
        _finish(db, position.mailbox_id, error)
        db.commit()
    if stored:
        logger.info("Mail: %d new", stored)
    return error


def sorting_stopped(db: Session, owner: User, error: str, *, may_pass: bool) -> None:
    """Remember why new email is not being sorted, and tell the owner once.

    `may_pass`: the provider may work again by itself, so it has an hour to do it.
    """
    mailbox = current_mailbox(db, owner)
    if mailbox is None:
        return
    mailbox = _locked(db, mailbox.id)
    mailbox.sorting_error = error
    since = mailbox.sorting_error_since = mailbox.sorting_error_since or utcnow()
    waited = as_utc(since) <= utcnow() - SORTING_MAY_PASS
    if not mailbox.sorting_error_told and (waited or not may_pass):
        mailbox.sorting_error_told = True
        text = "New email is not being sorted, so nobody tells you if one needs a reply."
        push.report_problem(db, owner.id, kind=NOTICE_KIND, text=text, link="/mail")
    db.flush()


def sorting_works(db: Session, owner: User) -> None:
    db.execute(
        update(Mailbox)
        .where(Mailbox.user_id == owner.id, Mailbox.sorting_error_since.is_not(None))
        .values(sorting_error=None, sorting_error_since=None, sorting_error_told=False)
    )


def unsorted(db: Session, owner: User) -> list[uuid.UUID]:
    """The recent emails that a model has to read, newest first.

    Those that arrived while nothing could be sorted count as recent.
    """
    mailbox = current_mailbox(db, owner)
    stopped = mailbox.sorting_error_since if mailbox is not None else None
    since = (as_utc(stopped) if stopped is not None else utcnow()) - SORTED_WITHIN
    return list(
        db.scalars(
            scope_to_owner(select(Email.id), Email.user_id, owner)
            .where(
                Email.category.is_(None),
                Email.bulk.is_(False),
                Email.text.is_not(None),
                Email.created_at > since,
                or_(Email.imported.is_(False), Email.received_at > since),
            )
            .order_by(Email.received_at.desc(), Email.id)
        )
    )


def save_sorting(
    db: Session,
    email_id: uuid.UUID,
    *,
    category: str,
    urgent: bool,
    summary: str,
    replaces: str | None = None,
) -> None:
    """Store what the model said, once, and tell the owner if someone waits for an answer.

    Only if the category is still `replaces`: none, or the one a second look started from.
    """
    email = db.scalar(select(Email).where(Email.id == email_id).with_for_update())
    if email is None or email.category != replaces:
        return
    email.category = category
    email.urgent = urgent
    email.summary = summary
    if category == "reply":
        owner = db.get_one(User, email.user_id)
        # As a job, it waits for the end of the quiet hours. Never `urgent`: a stranger wrote
        # the text that says so.
        enqueue(db, owner, kind=JOB_KIND, payload={"email_id": str(email.id)})
    db.flush()


def deliver_notice(db: Session, job: Job) -> None:
    """Job handler. The words are ours and the sender's, not the model's."""
    email = db.scalar(
        select(Email).where(
            Email.id == uuid.UUID(job.payload["email_id"]), Email.user_id == job.user_id
        )
    )
    if email is None:
        return
    needs = "An urgent email needs a reply" if email.urgent else "An email needs a reply"
    sender = email.from_address[:150] or "an unknown sender"
    text = f"{needs}. From {sender}: “{email.subject[:200] or '(no subject)'}”"
    notify(db, email.user_id, kind=NOTICE_KIND, text=text, link=f"/mail/{email.id}")
    push.announce(db, email.user_id, "mail")


def current_mailbox(db: Session, user: User) -> Mailbox | None:
    """The one being read. The account in `.env` can change, and its old row stays."""
    last_used = func.coalesce(Mailbox.checked_at, Mailbox.created_at)
    stmt = scope_to_owner(select(Mailbox), Mailbox.user_id, user).order_by(last_used.desc())
    mailbox: Mailbox | None = db.scalar(stmt.limit(1))
    return mailbox


def has_stopped(mailbox: Mailbox) -> bool:
    """Only this tells the owner: a process that is not running cannot report it."""
    last_sign = as_utc(mailbox.checked_at or mailbox.created_at)
    return mailbox.last_error is None and last_sign < utcnow() - STOPPED_AFTER


def sender_for(db: Session, user: User, email: Email) -> str | None:
    """The address a reply would leave from; None if this mailbox cannot send."""
    mailbox = current_mailbox(db, user)
    if mailbox is None or mailbox.id != email.mailbox_id:
        return None
    return mailbox.send_from


def list_emails(
    db: Session,
    user: User,
    *,
    search: str | None = None,
    category: str | None = None,
    bulk: bool | None = None,
    for_model: bool = False,
    limit: int,
    offset: int,
) -> tuple[list[Email], int]:
    """One page of the user's email, newest first, and the total. Never searches the text.

    `for_model` leaves out the imported email that no model has read (ADR 0015).
    """
    stmt = scope_to_owner(select(Email), Email.user_id, user)
    if for_model:
        stmt = stmt.where(or_(Email.imported.is_(False), Email.category.is_not(None)))
    if category is not None:
        stmt = stmt.where(Email.category == category)
    if bulk is not None:
        stmt = stmt.where(Email.bulk.is_(bulk))
    if search:
        columns = (Email.subject, Email.from_name, Email.from_address)
        stmt = stmt.where(or_(*(contains(column, search) for column in columns)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = (
        stmt.options(defer(Email.text))
        .order_by(Email.received_at.desc(), Email.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(page)), total


def get_email(db: Session, user: User, email_id: uuid.UUID) -> Email:
    stmt = scope_to_owner(select(Email), Email.user_id, user).where(Email.id == email_id)
    email: Email | None = db.scalar(stmt)
    if email is None:
        raise EmailNotFoundError()
    return email


def get_draft(db: Session, user: User, email_id: uuid.UUID) -> Draft | None:
    draft: Draft | None = db.scalar(
        scope_to_owner(select(Draft), Draft.user_id, user).where(Draft.email_id == email_id)
    )
    return draft


def lock_email(db: Session, user: User, email_id: uuid.UUID) -> None:
    """Its draft and its replies change one at a time, until the caller commits."""
    db.refresh(get_email(db, user, email_id), with_for_update=True)


def latest_reply(db: Session, email_id: uuid.UUID) -> Reply | None:
    return db.scalar(
        select(Reply)
        .where(Reply.email_id == email_id)
        .order_by(Reply.created_at.desc(), Reply.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )


def check_not_sending(db: Session, email_id: uuid.UUID) -> None:
    reply = latest_reply(db, email_id)
    if reply is not None and reply.state[0] in ("approved", "sending"):
        raise ReplyInProgressError()


def save_draft(db: Session, user: User, email_id: uuid.UUID, text: str) -> Draft:
    """Write the reply to an email, in place of the one there was."""
    lock_email(db, user, email_id)  # two at once must not both create it
    check_not_sending(db, email_id)
    draft = get_draft(db, user, email_id)
    if draft is None:
        draft = Draft(user_id=user.id, email_id=email_id, text=text)
        db.add(draft)
    else:
        draft.text = text
        draft.proposed = False
        draft.updated_at = utcnow()
    db.flush()
    return draft


def without_draft(db: Session, owner: User) -> list[uuid.UUID]:
    """The recent emails that need a reply and nobody has started to answer, newest first."""
    return list(
        db.scalars(
            scope_to_owner(select(Email.id), Email.user_id, owner)
            .where(
                Email.category == "reply",
                Email.draft_tried.is_(False),
                Email.text.is_not(None),
                Email.created_at > utcnow() - SORTED_WITHIN,
                ~exists().where(Draft.email_id == Email.id),
                ~exists().where(DraftFile.email_id == Email.id),
                ~exists().where(Reply.email_id == Email.id),
            )
            .order_by(Email.received_at.desc(), Email.id)
        )
    )


def propose_draft(db: Session, owner: User, email_id: uuid.UUID, text: str | None) -> None:
    """Keep the draft that CIELITH wrote by itself, never in place of something of the owner's.

    Without a text, it only remembers that it could not.
    """
    lock_email(db, owner, email_id)
    db.get_one(Email, email_id).draft_tried = True
    started = get_draft(db, owner, email_id) is not None
    if text and not started and latest_reply(db, email_id) is None:
        db.add(Draft(user_id=owner.id, email_id=email_id, text=text, proposed=True))
    db.flush()


def delete_draft(db: Session, user: User, email_id: uuid.UUID) -> None:
    """With its files."""
    lock_email(db, user, email_id)
    check_not_sending(db, email_id)
    draft = get_draft(db, user, email_id)
    if draft is not None:
        db.delete(draft)
    db.execute(delete(DraftFile).where(DraftFile.email_id == email_id))
    db.flush()


def erase_old_content(db: Session) -> None:
    """Texts and files. An approved reply whose files are gone is not sent (`replies.claim`)."""
    db.execute(delete(DraftFile).where(DraftFile.created_at < utcnow() - TEXT_KEPT))
    # A draft can quote the email. One that the owner still changes is kept.
    db.execute(delete(Draft).where(Draft.updated_at < utcnow() - TEXT_KEPT))
    for model in (Email, Reply):
        db.execute(
            update(model)
            .where(model.text.is_not(None), model.created_at < utcnow() - TEXT_KEPT)
            .values(text=None)
        )
