import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.modules.mail.imap import Fetched, Inbox, MailError
from app.modules.mail.models import Email, Mailbox
from app.modules.mail.parsing import parse
from app.modules.notifications.service import notify
from app.modules.users.models import User
from app.modules.users.service import normalize_email

logger = logging.getLogger(__name__)

SessionOpener = Callable[[], AbstractContextManager[Session]]

NOTICE_KIND = "mail"
TEXT_KEPT = timedelta(days=30)


class Position(NamedTuple):
    mailbox_id: uuid.UUID
    uid_validity: int | None
    last_uid: int | None


def _position(db: Session, owner_email: str, account: str) -> Position | None:
    """Where to continue reading; None if the owner's account does not exist."""
    user = db.scalar(select(User).where(User.email == normalize_email(owner_email), User.is_active))
    if user is None:
        return None
    mailbox = db.scalar(
        select(Mailbox).where(Mailbox.user_id == user.id, Mailbox.account == account)
    )
    if mailbox is None:
        mailbox = Mailbox(user_id=user.id, account=account)
        db.add(mailbox)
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
        notify(db, mailbox.user_id, kind=NOTICE_KIND, text=text)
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
    parsed = parse(fetched.raw, truncated=fetched.truncated)
    db.add(
        Email(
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
    )
    db.flush()
    return True


def _finish(db: Session, mailbox_id: uuid.UUID, error: str | None) -> None:
    mailbox = _locked(db, mailbox_id)
    if error == "auth" and mailbox.last_error != "auth":
        text = (
            "Your mail server rejected the user name or the password, so no email is being "
            "read. Check the MAIL_ variables in .env."
        )
        notify(db, mailbox.user_id, kind=NOTICE_KIND, text=text)
    mailbox.last_error = error
    if error is None:
        mailbox.checked_at = utcnow()


def check(
    open_session: SessionOpener,
    connect: Callable[[], AbstractContextManager[Inbox]],
    *,
    owner_email: str,
    account: str,
) -> str | None:
    """Store the messages that arrived since the last check. Returns `Mailbox.last_error`.

    Each one is committed with the new position, so a crash neither loses nor repeats any.
    """
    with open_session() as db:
        position = _position(db, owner_email, account)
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
    except MailError as failure:
        error = failure.kind
        logger.warning("Mail: the inbox could not be read (%s)", error)
    with open_session() as db:
        _finish(db, position.mailbox_id, error)
        db.commit()
    if stored:
        logger.info("Mail: %d new", stored)
    return error


def erase_old_text(db: Session) -> None:
    db.execute(
        update(Email)
        .where(Email.text.is_not(None), Email.created_at < utcnow() - TEXT_KEPT)
        .values(text=None)
    )
