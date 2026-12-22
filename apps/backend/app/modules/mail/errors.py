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
