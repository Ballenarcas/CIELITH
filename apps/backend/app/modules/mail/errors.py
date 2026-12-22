from app.core.errors import AppError


class EmailNotFoundError(AppError):
    # Also raised for email owned by someone else, so its existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Email not found.")


class EmailTextErasedError(AppError):
    status_code = 409
    code = "email_text_erased"

    def __init__(self) -> None:
        super().__init__("The text of this email was erased, so a model cannot answer it.")
