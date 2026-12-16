from app.core.errors import AppError


class MemoryNotFoundError(AppError):
    # Also raised for memories owned by someone else, so their existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Memory not found.")
