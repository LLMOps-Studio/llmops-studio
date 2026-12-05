"""Errors of the service clients."""


class LabCallError(RuntimeError):
    """A lab did not answer, or answered with an error status."""

    def __init__(self, lab: str, path: str, reason: str) -> None:
        super().__init__(f"{lab} lab {path}: {reason}")
        self.lab = lab
        self.path = path
