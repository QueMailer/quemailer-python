# Typed error for the QueMailer SDK. Provider internals and secrets are never
# carried here, and the API key never appears in the message or repr.
from __future__ import annotations

from typing import Dict, Optional, Union

# The `errors` object the API returns: field name -> message, or field -> {sub: message}.
ValidationErrors = Dict[str, Union[str, Dict[str, str]]]

# Map an HTTP status to a stable error_type, matching the QueMailer API.
_ERROR_TYPE_BY_STATUS = {
    400: "bad_request",
    401: "unauthorized",
    402: "payment_required",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limit_exceeded",
}


class QueMailerError(Exception):
    """Every error the SDK raises. Inspect ``status_code`` / ``error_type`` or the
    ``is_*`` helpers to branch. ``status_code`` is 0 for a network failure and 408
    for a timeout. All arguments but ``message`` default, so the error survives a
    pickle round trip (e.g. across a Celery boundary)."""

    def __init__(
        self,
        message: str,
        status_code: int = 0,
        errors: Optional[ValidationErrors] = None,
        error_type: Optional[str] = None,
        request_id: Optional[str] = None,
        retry_after: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.errors: ValidationErrors = errors or {}
        self.error_type = error_type or _ERROR_TYPE_BY_STATUS.get(status_code, "internal_error")
        #: The server's X-Request-Id, when present — quote it in a bug report.
        self.request_id = request_id
        #: Seconds to wait before retrying, from the Retry-After header on a 429.
        self.retry_after = retry_after

    @property
    def is_validation_error(self) -> bool:
        return self.error_type == "validation_error" or self.status_code == 422

    @property
    def is_authentication_error(self) -> bool:
        return self.error_type in ("unauthorized", "forbidden") or self.status_code in (401, 403)

    @property
    def is_rate_limit_error(self) -> bool:
        return self.error_type == "rate_limit_exceeded" or self.status_code == 429

    def __str__(self) -> str:
        return self.message

    def __repr__(self) -> str:  # never include errors payload or any key
        return (
            f"QueMailerError(message={self.message!r}, status_code={self.status_code}, "
            f"error_type={self.error_type!r})"
        )
