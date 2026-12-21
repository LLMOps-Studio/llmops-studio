"""Errors of the ``evenbeam`` command line tool."""


class CliError(Exception):
    """A problem that stops the command; the message is for the user."""

    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code
