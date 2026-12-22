import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.schemas import UtcDatetime

# The same as `models.CATEGORIES`.
Category = Literal["reply", "info", "noise", "unsure"]


class MailStatusOut(BaseModel):
    """Whether an inbox has ever been read for this account, and how the last check went."""

    set_up: bool
    checked_at: UtcDatetime | None = None
    last_error: Literal["auth", "connection"] | None = None


class EmailOut(BaseModel):
    """An email in the list. Everything but the dates and flags was written by a stranger."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    received_at: UtcDatetime
    from_name: str
    from_address: str
    subject: str
    bulk: bool
    category: Category | None
    urgent: bool
    summary: str | None


class EmailDetailOut(EmailOut):
    reply_to: str | None
    text: str | None  # null once it has been erased
    truncated: bool
    attachments: list[str]
