"""Typed application errors -> uniform JSON error responses (no stack traces leaked)."""


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, code: str | None = None, status_code: int | None = None,
                 details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.details = details or {}


class AuthenticationError(AppError):
    status_code = 401
    code = "authentication_failed"


class AuthorizationError(AppError):
    status_code = 403
    code = "forbidden"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class ReplayError(AppError):
    status_code = 409
    code = "replay_detected"


class AcquisitionError(AppError):
    """Sample could not be acquired / failed quality control (FTA)."""
    status_code = 422
    code = "acquisition_error"


class LockedError(AppError):
    status_code = 423
    code = "account_locked"


class RateLimitError(AppError):
    status_code = 429
    code = "rate_limited"


class DegradedServiceError(AppError):
    status_code = 503
    code = "service_degraded"
