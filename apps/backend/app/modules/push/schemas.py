from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.push import webpush

# The address comes from the browser, so the server could be told to call anything. Only the
# push services of Chrome and Edge, Firefox, Safari and Windows, by their exact names: no port,
# user name or redirect can lead somewhere else.
PUSH_SERVICES = (
    r"^https://([a-z0-9-]+\.)*"
    r"(fcm\.googleapis\.com|push\.services\.mozilla\.com|push\.apple\.com|notify\.windows\.com)"
    r"/[!-~]+$"
)


class PushStatus(BaseModel):
    # What the browser needs to turn notifications on. Null while the server cannot send them.
    public_key: str | None


class PushDeviceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: Annotated[str, Field(max_length=2048, pattern=PUSH_SERVICES)]
    p256dh: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{87}$")]
    auth: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{22}$")]

    @field_validator("p256dh")
    @classmethod
    def _is_a_public_key(cls, value: str) -> str:
        webpush.load_public(value)
        return value
