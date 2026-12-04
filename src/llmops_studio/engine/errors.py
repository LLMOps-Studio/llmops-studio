"""Errors of the workflow engine."""

from .models import ValidationIssue


class EngineError(Exception):
    """Base class of all engine errors."""


class UnknownNodeTypeError(EngineError):
    def __init__(self, node_type: str) -> None:
        super().__init__(f"unknown node type '{node_type}'")
        self.node_type = node_type


class DuplicateNodeTypeError(EngineError):
    def __init__(self, node_type: str) -> None:
        super().__init__(f"node type '{node_type}' is already registered")
        self.node_type = node_type


class WorkflowValidationError(EngineError):
    """The workflow cannot run. ``issues`` lists every problem, not only the first."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        super().__init__("; ".join(issue.message for issue in issues))
        self.issues = issues


class NodeOutputError(EngineError):
    """A node returned outputs that do not match its spec."""
