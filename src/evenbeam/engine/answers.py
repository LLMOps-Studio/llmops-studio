"""Keeps each answer of a run as it arrives.

A run that a person stops, or that breaks, does not lose its answers: a
later run can continue with them.
"""

from typing import Any


class AnswerLog:
    """This one keeps nothing (tests, a workflow without a database)."""

    async def begin(
        self, run_id: str, node_id: str, total: int
    ) -> dict[tuple[str, int], dict[str, Any]]:
        """Say how many answers the node wants. Returns the rows that an
        earlier run already has, by item and rerun."""
        return {}

    async def add(
        self, run_id: str, node_id: str, item_id: str, rerun: int, row: dict[str, Any]
    ) -> None:
        """Keep one row."""
