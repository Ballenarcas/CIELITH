import uuid

from pydantic import BaseModel, ConfigDict


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    display_name: str


class UserSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    timezone: str
    locale: str
