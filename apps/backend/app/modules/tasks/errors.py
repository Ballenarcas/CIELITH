from app.core.errors import AppError


class TaskNotFoundError(AppError):
    # Also raised for tasks owned by someone else, so their existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Task not found.")
