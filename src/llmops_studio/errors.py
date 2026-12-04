"""Errors that studio-core returns to API clients.

Every error response has the same body:
``{"error": {"code": ..., "message": ..., "details": [...]}}``.
"""

from typing import Any


class StudioError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message: str, details: list[Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []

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
