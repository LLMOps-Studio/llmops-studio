"""Models of the dataset and prompt catalogs."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class DatasetSummary(BaseModel):
    # Path under the datasets directory, e.g. "suites/chat.jsonl".
    path: str
    items: int
    size_bytes: int
    # The gate reports name this hash: a changed file is a new dataset.
    sha256: str
    fields: list[str]
    expected_field: str | None
    # "name@version" of each suite that reads the file.
    suites: list[str]


class DatasetSample(BaseModel):
    path: str
    total: int
    rows: list[dict[str, Any]]


class PromptEntry(BaseModel):
    project: str
    # The team of the project; None for a personal project.
    team: str | None
    name: str
    version: str
    system: str
    template: str
    # Placeholders of the template, e.g. ["context", "question"].
    variables: list[str]
    # Agent versions that use this prompt, newest first.
    used_by: list[str]
    created_at: datetime
