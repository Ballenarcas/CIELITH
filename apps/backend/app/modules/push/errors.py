from app.core.errors import AppError


class PushOffError(AppError):
    status_code = 409
    code = "push_off"

    def __init__(self) -> None:
        super().__init__("The server has no key to send notifications with.")


class PushRefusedError(Exception):
    """The push service did not take the notification."""
