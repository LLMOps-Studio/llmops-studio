"""Errors of a judge."""


class JudgeSilentError(RuntimeError):
    """The judge gave no clear answer. The gate then ends with ERROR: no
    verdict of a judge is never a PASS."""

    def __init__(self, judge: str, item_id: str, detail: str) -> None:
        super().__init__(f"{judge} gave no verdict for item '{item_id}': {detail}")
