"""Errors that studio-core returns to API clients.

Every error response has the same body:
``{"error": {"code": ..., "message": ..., "details": [...]}}``.
"""

from typing import Any


class StudioError(Exception):
    status = 500
    code = "internal_error"

    def __init__(
        self,
        message: str,
        details: list[Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []
        self.headers = headers or {}

    def to_body(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class RunNotFoundError(StudioError):
    status = 404
    code = "run_not_found"

    def __init__(self, run_id: str) -> None:
        super().__init__(f"run '{run_id}' does not exist")


class InvalidWorkflowError(StudioError):
    status = 422
    code = "invalid_workflow"


class InvalidInputError(StudioError):
    """A request that is well-formed but breaks a rule, e.g. a bad upload."""

    status = 422
    code = "invalid_input"


class UnsafeFileError(InvalidInputError):
    """An upload with content that studio-core does not store: an archive,
    a program, a pickle, or a PDF with active content. The audit log gets
    ``upload.rejected``."""

    code = "unsafe_file"


class NotFoundError(StudioError):
    status = 404
    code = "not_found"


class ConflictError(StudioError):
    status = 409
    code = "conflict"


class UnauthenticatedError(StudioError):
    status = 401
    code = "unauthenticated"

    def __init__(self, message: str = "sign in or send an API key") -> None:
        super().__init__(message, headers={"WWW-Authenticate": "Bearer"})


class ForbiddenError(StudioError):
    status = 403
    code = "forbidden"


class CsrfError(StudioError):
    status = 403
    code = "csrf_failed"

    def __init__(self) -> None:
        super().__init__("missing or wrong X-CSRF-Token header")


class TooManyAttemptsError(StudioError):
    status = 429
    code = "too_many_attempts"

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(
            f"too many sign-in attempts; try again in {retry_after_s} s",
            headers={"Retry-After": str(retry_after_s)},
        )


class QuotaExceededError(StudioError):
    """A project used its daily model requests or tokens."""

    status = 429
    code = "quota_exceeded"
