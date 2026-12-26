from app.ai.providers.base import ProviderError
from app.core.errors import AppError


class BudgetExceededError(AppError):
    status_code = 402
    code = "budget_exceeded"


class ProviderNotConfiguredError(AppError):
    status_code = 409
    code = "provider_not_configured"


class UnknownModelError(AppError):
    status_code = 422
    code = "unknown_model"


class ModelNotVerifiedError(AppError):
    """The model's metadata has not been verified, so it cannot be selected or used.

    Raised instead of ever switching to another model or provider.
    """

    status_code = 422
    code = "model_not_verified"

    def __init__(self, provider: str, model: str, label: str) -> None:
        super().__init__(
            f"{label} ({provider}) is not available: its details have not been verified. "
            "Choose another model in Settings."
        )
        self.details = {"provider": provider, "model": model}


class UnsupportedEffortError(AppError):
    status_code = 422
    code = "unsupported_effort"


class GenerationInProgressError(AppError):
    status_code = 409
    code = "generation_in_progress"


class BackgroundOffError(AppError):
    status_code = 409
    code = "background_off"

    def __init__(self) -> None:
        super().__init__("No model has been chosen for background work.")


class NothingToAnswerError(AppError):
    status_code = 409
    code = "nothing_to_answer"


class DraftFailedError(AppError):
    """The model gave no usable text. The draft there was is still there."""

    status_code = 502
    code = "draft_failed"


class DictationOffError(AppError):
    status_code = 409
    code = "dictation_off"

    def __init__(self) -> None:
        super().__init__("Dictation is off. Turn it on in Settings.")


class UnusableAudioError(AppError):
    status_code = 422
    code = "unusable_audio"

    def __init__(self) -> None:
        super().__init__("The recording is empty or damaged. Try again.")


class RecordingTooLongError(AppError):
    status_code = 413
    code = "recording_too_long"

    def __init__(self, seconds: int) -> None:
        super().__init__(f"A recording can last {seconds} seconds at most.")


class DictationFailedError(AppError):
    status_code = 502
    code = "dictation_failed"


class VoiceUnavailableError(AppError):
    status_code = 503
    code = "voice_unavailable"

    def __init__(self) -> None:
        super().__init__("The server has no voice installed.")


class AiRateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"


def not_configured(error: ProviderError) -> ProviderNotConfiguredError:
    return ProviderNotConfiguredError(
        f"The {error.provider} provider has no API key configured on the server."
    )


class ActionNotFoundError(AppError):
    # Also raised for another user's action, so its existence is not disclosed.
    status_code = 404
    code = "action_not_found"

    def __init__(self) -> None:
        super().__init__("Action not found.")


class ActionAlreadyUndoneError(AppError):
    status_code = 409
    code = "action_already_undone"

    def __init__(self) -> None:
        super().__init__("This change was already undone.")


class ActionConflictError(AppError):
    status_code = 409
    code = "action_conflict"

    def __init__(self) -> None:
        super().__init__("It changed after the assistant's edit, so undoing would lose newer work.")


class ApprovalNotFoundError(AppError):
    # Also raised for another user's approval, so its existence is not disclosed.
    status_code = 404
    code = "approval_not_found"

    def __init__(self) -> None:
        super().__init__("Approval not found.")


class ApprovalRefusedError(AppError):
    """The approval cannot be used. Nothing was changed, but the log entry must be committed."""

    status_code = 409


class ApprovalAlreadyDecidedError(ApprovalRefusedError):
    code = "approval_already_decided"

    def __init__(self) -> None:
        super().__init__("This request was already decided.")


class ApprovalExpiredError(ApprovalRefusedError):
    code = "approval_expired"

    def __init__(self) -> None:
        super().__init__("This request has expired. Ask the assistant again.")


class ApprovalMismatchError(ApprovalRefusedError):
    code = "approval_mismatch"

    def __init__(self) -> None:
        super().__init__("This request is not the one you saw. Nothing was changed.")
