"""Errors of the gateway admin API."""

from evenbeam.errors import StudioError


class GatewayAdminError(StudioError):
    """The gateway admin API did not answer, or refused the call."""

    status = 503
    code = "gateway_admin_unavailable"


class GatewayRefusedError(StudioError):
    """The gateway answered that a change is not possible, and why."""

    # Other answers become 502, so that a 401 or 403 of the gateway does
    # not look like one of studio-core.
    SAME_STATUS = (404, 409, 422)

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status if status in self.SAME_STATUS else 502
        self.code = code
