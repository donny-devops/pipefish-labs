"""Shared error types for the server platform."""


class PlatformError(Exception):
    """Base error carrying an HTTP-ish status and a stable error code."""

    status_code = 500
    code = "platform_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class ConfigError(PlatformError):
    status_code = 500
    code = "config_error"


class AuthError(PlatformError):
    status_code = 401
    code = "unauthorized"


class ForbiddenError(PlatformError):
    status_code = 403
    code = "forbidden"


class NotFoundError(PlatformError):
    status_code = 404
    code = "not_found"


class ConflictError(PlatformError):
    status_code = 409
    code = "conflict"


class CapabilityError(PlatformError):
    status_code = 501
    code = "capability_not_supported"


class QueryRejectedError(PlatformError):
    status_code = 400
    code = "query_rejected"


class RateLimitError(PlatformError):
    status_code = 429
    code = "rate_limited"
