"""Errors of a trial question."""

from evenbeam.errors import StudioError


class ModelCallError(StudioError):
    """The model did not answer, or the gateway refused the question."""

    status = 502
    code = "model_call_failed"
