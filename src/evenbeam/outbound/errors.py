"""Errors of requests to outside addresses."""

from evenbeam.errors import InvalidInputError, StudioError


class AddressRefusedError(InvalidInputError):
    """The address may not get a request, whoever allows it."""

    code = "address_refused"


class OutboundError(StudioError):
    """The outside address did not give a usable answer."""

    status = 502
    code = "outbound_failed"
