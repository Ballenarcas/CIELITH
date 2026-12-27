import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.core.schemas import UtcDatetime
from app.modules.mail.parsing import TEXT_MAX_CHARS, clean

# The same as `models.CATEGORIES`.
Category = Literal["reply", "info", "noise", "unsure"]


class MailStatusOut(BaseModel):
    """Whether an inbox has ever been read for this account, and how the last check went."""

    set_up: bool
    checked_at: UtcDatetime | None = None
    last_error: Literal["auth", "connection"] | None = None
    # Why new email is not being sorted: a limit, the model, its key or its provider.
    sorting_error: Literal["budget", "model", "key", "provider"] | None = None
    # Nothing has read it for a while, and without an error: the mail process is not running.
    stopped: bool = False
    # Of older email: whether one is under way, how many the last one added (null if there was
    # none) and whether it left some out.
    importing: bool = False
    import_count: int | None = None
    import_capped: bool = False


class ImportAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: Literal[7, 30]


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


def _draft_text(text: str) -> str:
    text = clean(text).strip()
    if not text:
        raise ValueError("empty")
    return text


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, Field(max_length=TEXT_MAX_CHARS), AfterValidator(_draft_text)]


class DraftAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instructions: Annotated[str, Field(max_length=2_000), AfterValidator(str.strip)] = ""


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    text: str
    proposed: bool
    updated_at: UtcDatetime


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    name: str
    size: int


class DraftFileOut(FileOut):
    id: uuid.UUID


class ReplyPreviewOut(BaseModel):
    """What approving sends, and the hash that approves exactly this."""

    model_config = ConfigDict(from_attributes=True)
    sender: str
    recipient: str
    subject: str
    text: str
    files: list[FileOut]
    args_hash: str


class ReplyConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    args_hash: str = Field(min_length=64, max_length=64)


class ReplyOut(BaseModel):
    id: uuid.UUID
    recipient: str
    subject: str
    text: str | None  # null once it has been erased
    files: list[FileOut]
    status: Literal["approved", "sending", "sent", "failed", "review"]
    error: Literal["auth", "connection", "rejected", "expired", "files"] | None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class EmailDetailOut(EmailOut):
    reply_to: str | None
    text: str | None  # null once it has been erased
    truncated: bool
    attachments: list[str]
    draft: DraftOut | None = None
    files: list[DraftFileOut] = []  # those the owner added to the reply
    can_send: bool = False
    replies: list[ReplyOut] = []
