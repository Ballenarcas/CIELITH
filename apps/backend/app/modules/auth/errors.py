from app.core.errors import AppError


class InvalidCredentialsError(AppError):
    status_code = 401
    code = "invalid_credentials"


class WrongPasswordError(AppError):
    """Of someone who is signed in. Not a 401, which ends the session in the page."""

    status_code = 422
    code = "wrong_password"


class NotAuthenticatedError(AppError):
    status_code = 401
    code = "not_authenticated"


class CsrfError(AppError):
    status_code = 403
    code = "csrf_failed"


class RegistrationClosedError(AppError):
    status_code = 403
    code = "registration_closed"


class InvalidRegistrationCodeError(AppError):
    status_code = 403
    code = "invalid_registration_code"


class EmailTakenError(AppError):
    status_code = 409
    code = "email_taken"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
