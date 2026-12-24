from app.core.errors import AppError


class EmailNotFoundError(AppError):
    # Also raised for email owned by someone else, so its existence is not disclosed.
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("Email not found.")


class NoMailboxError(AppError):
    status_code = 409
    code = "no_mailbox"

    def __init__(self) -> None:
        super().__init__("There is no mailbox to import from.")


class ImportInProgressError(AppError):
    status_code = 409
    code = "import_in_progress"

    def __init__(self) -> None:
        super().__init__("Older email is already being imported. Wait until it ends.")


class DraftFileNotFoundError(AppError):
    status_code = 404
    code = "not_found"

    def __init__(self) -> None:
        super().__init__("File not found.")


class FilesTooLargeError(AppError):
    status_code = 413
    code = "files_too_large"

    def __init__(self, max_bytes: int) -> None:
        limit = max_bytes // 1_000_000
        super().__init__(f"The files of a reply can take up to {limit} MB together.")


class TooManyFilesError(AppError):
    status_code = 409
    code = "too_many_files"

    def __init__(self, max_files: int) -> None:
        super().__init__(f"A reply can have up to {max_files} files.")


class EmailTextErasedError(AppError):
    status_code = 409
    code = "email_text_erased"

    def __init__(self) -> None:
        super().__init__("The text of this email was erased, so a model cannot answer it.")


class _ReplyRefusedError(AppError):
    status_code = 409


class NoDraftError(_ReplyRefusedError):
    code = "no_draft"

    def __init__(self) -> None:
        super().__init__("There is no saved draft to send.")


class SendingOffError(_ReplyRefusedError):
    code = "sending_off"

    def __init__(self) -> None:
        super().__init__("Sending is not set up for this mailbox.")


class BadRecipientError(_ReplyRefusedError):
    code = "bad_recipient"

    def __init__(self) -> None:
        super().__init__("CIELITH cannot write to this address. Answer from your mailbox.")


class ReplyInProgressError(_ReplyRefusedError):
    code = "reply_in_progress"

    def __init__(self) -> None:
        super().__init__("A reply to this email is being sent. Wait until it ends.")


class ReplyChangedError(_ReplyRefusedError):
    code = "reply_changed"

    def __init__(self) -> None:
        super().__init__("This is no longer what you were shown. Nothing was sent: review it.")
