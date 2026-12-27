import uuid
from datetime import time
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    PlainSerializer,
    field_validator,
    model_validator,
)

from app.core.schemas import reject_null
from app.core.time import user_zone


def _whole_local_minute(value: time) -> time:
    if value.tzinfo is not None or value.second or value.microsecond:
        raise ValueError("Use a local time as HH:MM.")
    return value


LocalTime = Annotated[
    time,
    AfterValidator(_whole_local_minute),
    PlainSerializer(lambda value: f"{value:%H:%M}", when_used="json"),
]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    display_name: str


class UserSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    timezone: str
    locale: str
    quiet_start: LocalTime | None
    quiet_end: LocalTime | None
    briefing_at: LocalTime | None
    event_notice_minutes: int | None


class UserSettingsUpdate(BaseModel):
    """Partial update. Quiet hours change together; both null turns them off."""

    model_config = ConfigDict(extra="forbid")
    timezone: str | None = None
    quiet_start: LocalTime | None = None
    quiet_end: LocalTime | None = None
    briefing_at: LocalTime | None = None
    # Before each event of the calendar; null turns it off.
    event_notice_minutes: Literal[5, 10, 15, 30, 60] | None = None

    _required = field_validator("timezone")(reject_null)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        if len(value) > 64 or user_zone(value)[1] != value:
            raise ValueError("Unknown time zone.")
        return value

    @model_validator(mode="after")
    def _complete_quiet_hours(self) -> Self:
        sent = {"quiet_start", "quiet_end"} & self.model_fields_set
        if len(sent) == 1 or (self.quiet_start is None) != (self.quiet_end is None):
            raise ValueError("Send the start and the end of the quiet hours together.")
        if self.quiet_start is not None and self.quiet_start == self.quiet_end:
            raise ValueError("Quiet hours cannot start and end at the same time.")
        return self
