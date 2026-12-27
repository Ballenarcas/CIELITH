import uuid

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.schemas import Page, UtcDatetime


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    text: str
    link: str | None
    created_at: UtcDatetime
    read_at: UtcDatetime | None


class NotificationPage(Page[NotificationOut]):
    unread: int


class NotificationsRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class NotificationsAllRead(BaseModel):
    """`until`: when the newest one the owner saw was created."""

    model_config = ConfigDict(extra="forbid")
    until: AwareDatetime
