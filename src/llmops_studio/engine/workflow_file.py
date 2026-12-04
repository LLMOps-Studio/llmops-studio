"""Workflows as YAML files.

The UI exports and imports this format, and the gate CLI runs the same
file, so a workflow built on the canvas can run in CI unchanged.
"""

from pathlib import Path

import yaml

from .models import Workflow


class WorkflowFile:
    @staticmethod
    def loads(text: str) -> Workflow:
        return Workflow.model_validate(yaml.safe_load(text))

    @staticmethod
    def dumps(workflow: Workflow) -> str:
        return yaml.safe_dump(
            workflow.model_dump(mode="json"), sort_keys=False, allow_unicode=True
        )

    @classmethod
    def load(cls, path: Path) -> Workflow:
        return cls.loads(path.read_text(encoding="utf-8"))

    @classmethod
    def save(cls, workflow: Workflow, path: Path) -> None:
        path.write_text(cls.dumps(workflow), encoding="utf-8")
