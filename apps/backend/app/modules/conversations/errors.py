from app.core.errors import AppError


class ConversationNotFoundError(AppError):
    # Also raised for conversations owned by someone else, so their existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Conversation not found.")
