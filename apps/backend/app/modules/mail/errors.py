from app.core.errors import AppError


class EmailNotFoundError(AppError):
    # Also raised for email owned by someone else, so its existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Email not found.")
