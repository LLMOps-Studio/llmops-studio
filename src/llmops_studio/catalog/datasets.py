"""The datasets of the gate suites: files under the datasets directory."""

import hashlib
import json
from pathlib import Path
from typing import ClassVar

from llmops_studio.errors import NotFoundError
from llmops_studio.gates import SuiteStore

from .models import DatasetSample, DatasetSummary


class DatasetCatalog:
    """Datasets are JSONL files, reviewed in git like the suites. Uploads
    come with the quarantine of the file-security phase, not before."""

    MAX_SAMPLE: ClassVar[int] = 50

    def __init__(self, suites: SuiteStore, datasets_dir: str) -> None:
        self._suites = suites
        self._root = Path(datasets_dir).resolve()

    def all(self) -> list[DatasetSummary]:
        used: dict[str, list[str]] = {}
        expected: dict[str, str | None] = {}
        fields: dict[str, list[str]] = {}
        for name in self._suites.names():
            suite = self._suites.load(name)
            used.setdefault(suite.dataset.path, []).append(
                f"{suite.name}@{suite.version}"
            )
            expected[suite.dataset.path] = suite.dataset.expected_field
            fields[suite.dataset.path] = list(suite.dataset.fields)
        if not self._root.is_dir():
            return []
        summaries = []
        for file in sorted(self._root.rglob("*.jsonl")):
            path = file.relative_to(self._root).as_posix()
            content = file.read_bytes()
            summaries.append(
                DatasetSummary(
                    path=path,
                    items=sum(1 for line in content.splitlines() if line.strip()),
                    size_bytes=len(content),
                    sha256=hashlib.sha256(content).hexdigest(),
                    fields=fields.get(path) or self._first_keys(content),
                    expected_field=expected.get(path),
                    suites=used.get(path, []),
                )
            )
        return summaries

    def sample(self, path: str, limit: int = 20) -> DatasetSample:
        file = (self._root / path).resolve()
        if not (
            file.is_relative_to(self._root)
            and file.suffix == ".jsonl"
            and file.is_file()
        ):
            raise NotFoundError(f"dataset '{path}' does not exist")
        lines = [
            line
            for line in file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        count = max(1, min(limit, self.MAX_SAMPLE))
        return DatasetSample(
            path=path,
            total=len(lines),
            rows=[json.loads(line) for line in lines[:count]],
        )

    @staticmethod
    def _first_keys(content: bytes) -> list[str]:
        for line in content.splitlines():
            if line.strip():
                row = json.loads(line)
                return list(row) if isinstance(row, dict) else []
        return []
