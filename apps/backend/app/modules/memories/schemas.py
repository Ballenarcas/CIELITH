import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from app.core.schemas import UtcDatetime, reject_null
from app.modules.memories.models import CONTENT_MAX_LENGTH

Content = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=CONTENT_MAX_LENGTH)
]


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: Content
    pinned: bool = True


class MemoryUpdate(BaseModel):
    """Partial update: only fields present in the body change."""

    model_config = ConfigDict(extra="forbid")
    content: Content | None = None
    pinned: bool | None = None

    _required = field_validator("content", "pinned")(reject_null)


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    content: str
    pinned: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime
