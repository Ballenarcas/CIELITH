from app.core.errors import AppError


class ReminderInPastError(AppError):
    status_code = 422
    code = "reminder_in_past"

    def __init__(self) -> None:
        super().__init__("That time has already passed.")


class ReminderNotFoundError(AppError):
    # Also raised for reminders owned by someone else, so their existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Reminder not found.")
