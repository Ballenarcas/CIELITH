from app.core.errors import AppError


class ReminderNotFoundError(AppError):
    # Also raised for reminders owned by someone else, so their existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Reminder not found.")
