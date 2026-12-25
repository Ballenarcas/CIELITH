from typing import Literal

from pydantic import BaseModel


class BriefingItem(BaseModel):
    kind: Literal["event", "reminder"]
    # HH:MM in the user's time zone. Null if it lasts all day or started before today.
    time: str | None
    text: str


class BriefingOut(BaseModel):
    """What today has besides the tasks, which the page asks for on its own."""

    items: list[BriefingItem]
    emails: int
    calendar_failed: bool
    # Some event repeats in a way that is not understood, so it may be missing.
    calendar_incomplete: bool
