"""Errors of the gateway admin API."""

from llmops_studio.errors import StudioError


class GatewayAdminError(StudioError):
    """The gateway admin API did not answer, or refused the call."""

    status = 503
    code = "gateway_admin_unavailable"
