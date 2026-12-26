import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.core.schemas import UtcDatetime
from app.modules.conversations.models import MESSAGE_MAX_LENGTH, TITLE_MAX_LENGTH

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]
MessageContent = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MESSAGE_MAX_LENGTH)
]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    title: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    status: Literal["completed", "truncated", "interrupted", "error"]
    created_at: UtcDatetime


class MessageSend(BaseModel):
    """Body of the streaming endpoint.

    Omit `content` to answer the last user message again, which is how a failed or
    interrupted reply is retried without storing the question twice. `spoken` says that nobody
    read the text before sending it; a retry keeps what the stored message says.
    """

    model_config = ConfigDict(extra="forbid")
    content: MessageContent | None = None
    spoken: bool = False

    @model_validator(mode="after")
    def _spoken_needs_text(self) -> "MessageSend":
        if self.spoken and self.content is None:
            raise ValueError("spoken needs content")
        return self
