"""Work that follows the end of a run, such as writing a gate verdict."""

from abc import ABC, abstractmethod

from llmops_studio.engine import RunResult


class RunFinisher(ABC):
    @abstractmethod
    async def finished(self, run_id: str, result: RunResult | None) -> None:
        """``result`` is None when the run stopped outside the engine."""
