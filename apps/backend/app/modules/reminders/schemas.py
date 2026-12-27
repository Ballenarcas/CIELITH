import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, NaiveDatetime, StringConstraints

from app.core.schemas import UtcDatetime
from app.modules.reminders.models import TEXT_MAX_LENGTH

ReminderText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TEXT_MAX_LENGTH)
]


class ReminderCreate(BaseModel):
    """`at` is a local time in the user's time zone."""

    model_config = ConfigDict(extra="forbid")
    text: ReminderText
    at: NaiveDatetime


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    text: str
    remind_at: UtcDatetime
