"""The files the owner adds to a reply. No model ever sees them, not even their names.

They are deleted once the reply is sent, with the draft, or after 30 days (ADR 0012).
"""

import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.mail import service
from app.modules.mail.errors import (
    DraftFileNotFoundError,
    FilesTooLargeError,
    SendingOffError,
    TooManyFilesError,
)
from app.modules.mail.models import DraftFile
from app.modules.mail.parsing import one_line
from app.modules.users.models import User
from app.modules.users.service import scope_to_owner

# For all the files of a reply: encoded they take a third more, and Gmail accepts 25 MB.
MAX_BYTES = 15_000_000
MAX_FILES = 20
NAME_MAX = 150


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _name(name: str) -> str:
    """Without folders or invisible characters: a downloaded file can have a deceptive name."""
    name = one_line(name.replace("\\", "/").rpartition("/")[2])
    if len(name) > NAME_MAX:
        name = name[: NAME_MAX - 20] + name[-20:]  # keeps the extension
    return name or "file"


def list_files(db: Session, user: User, email_id: uuid.UUID) -> list[DraftFile]:
    """In the order they were added. Their content is only read when it is used."""
    return list(
        db.scalars(
            scope_to_owner(select(DraftFile), DraftFile.user_id, user)
            .where(DraftFile.email_id == email_id)
            .order_by(DraftFile.created_at, DraftFile.id)
        )
    )


def add_file(db: Session, user: User, email_id: uuid.UUID, name: str, content: bytes) -> DraftFile:
    service.lock_email(db, user, email_id)
    service.check_not_sending(db, email_id)
    if service.sender_for(db, user, service.get_email(db, user, email_id)) is None:
        raise SendingOffError()  # it could never leave
    present = list_files(db, user, email_id)
    if len(present) >= MAX_FILES:
        raise TooManyFilesError(MAX_FILES)
    if sum(file.size for file in present) + len(content) > MAX_BYTES:
        raise FilesTooLargeError(MAX_BYTES)
    file = DraftFile(
        user_id=user.id,
        email_id=email_id,
        name=_name(name),
        size=len(content),
        sha256=digest(content),
        content=content,
    )
    db.add(file)
    db.flush()
    return file


def remove_file(db: Session, user: User, email_id: uuid.UUID, file_id: uuid.UUID) -> None:
    service.lock_email(db, user, email_id)
    service.check_not_sending(db, email_id)
    file = next((f for f in list_files(db, user, email_id) if f.id == file_id), None)
    if file is None:
        raise DraftFileNotFoundError()
    db.delete(file)
    db.flush()
