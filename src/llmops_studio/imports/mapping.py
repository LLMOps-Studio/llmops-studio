"""Maps trace records to rows of a golden set."""

from typing import Any, ClassVar

from llmops_studio.errors import InvalidInputError

from .models import FieldMapping, MappedRow, TraceRecord


class RecordPath:
    """Reads one path of a trace record (see FieldMapping)."""

    NAMED: ClassVar[tuple[str, ...]] = (
        "last_user",
        "first_user",
        "system",
        "output",
        "model",
        "trace_id",
    )
    PREFIXES: ClassVar[tuple[str, ...]] = ("metadata.", "source.")

    @classmethod
    def check(cls, path: str) -> None:
        if path in cls.NAMED:
            return
        if any(
            path.startswith(prefix) and len(path) > len(prefix)
            for prefix in cls.PREFIXES
        ):
            return
        raise InvalidInputError(
            f"unknown path '{path}'; use one of {', '.join(cls.NAMED)}, "
            "metadata.<key> or source.<key>"
        )

    @classmethod
    def value(cls, record: TraceRecord, path: str) -> Any:
        if path == "last_user":
            return cls.by_role(record, "user", last=True)
        if path == "first_user":
            return cls.by_role(record, "user", last=False)
        if path == "system":
            return cls.by_role(record, "system", last=False)
        if path in ("output", "model", "trace_id"):
            return getattr(record, path)
        head, _, rest = path.partition(".")
        root: Any = record.metadata if head == "metadata" else record.source
        return cls.walk(root, rest.split("."))

    @staticmethod
    def by_role(record: TraceRecord, role: str, last: bool) -> str | None:
        found = [message.content for message in record.messages if message.role == role]
        if not found:
            return None
        return found[-1] if last else found[0]

    @staticmethod
    def walk(value: Any, keys: list[str]) -> Any:
        for key in keys:
            if isinstance(value, dict):
                value = value.get(key)
            elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
                value = value[int(key)]
            else:
                return None
        return value


class RecordPaths:
    """The paths that some records have a value for: the choices of the
    mapping form."""

    MAX_PATHS: ClassVar[int] = 200
    MAX_DEPTH: ClassVar[int] = 4

    @classmethod
    def found(cls, records: list[TraceRecord]) -> list[str]:
        paths: dict[str, None] = {}
        for record in records:
            for path in RecordPath.NAMED:
                if RecordPath.value(record, path) not in (None, ""):
                    paths.setdefault(path)
            cls.collect(record.metadata, "metadata", paths, 1)
            cls.collect(record.source, "source", paths, 1)
        return list(paths)[: cls.MAX_PATHS]

    @classmethod
    def collect(
        cls, value: Any, prefix: str, paths: dict[str, None], depth: int
    ) -> None:
        """Paths of the leaves (and lists) under ``prefix``, to MAX_DEPTH."""
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            path = f"{prefix}.{key}"
            if isinstance(item, dict) and depth < cls.MAX_DEPTH:
                cls.collect(item, path, paths, depth + 1)
            elif item not in (None, ""):
                paths.setdefault(path)


class TraceMapper:
    def __init__(self, mapping: FieldMapping) -> None:
        for path in mapping.fields.values():
            RecordPath.check(path)
        self.mapping = mapping

    def row(self, record: TraceRecord) -> MappedRow:
        fields: dict[str, Any] = {}
        missing = []
        for target, path in self.mapping.fields.items():
            value = RecordPath.value(record, path)
            if value is None or value == "":
                missing.append(target)
                fields[target] = ""
            else:
                fields[target] = value
        return MappedRow(trace_id=record.trace_id, fields=fields, missing=missing)
