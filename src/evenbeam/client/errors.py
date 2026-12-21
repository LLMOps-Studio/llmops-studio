"""Errors of the service clients."""


class StreamFailedError(RuntimeError):
    """The provider failed during a streamed answer: the gateway ended the
    stream with ``finish_reason: "error"``."""

    def __init__(self, model: str) -> None:
        super().__init__(f"the provider of model '{model}' failed during the answer")
        self.model = model


class LabCallError(RuntimeError):
    """A lab did not answer, or answered with an error status."""

    def __init__(self, lab: str, path: str, reason: str) -> None:
        super().__init__(f"{lab} lab {path}: {reason}")
        self.lab = lab
        self.path = path
