"""The rules an uploaded file must pass before it is stored."""

import json
from typing import Any, ClassVar

from llmops_studio.errors import InvalidInputError
from llmops_studio.uploads.guard import UploadGuard
from llmops_studio.uploads.reader import UploadReader

from .models import AssetKind, CheckedFile, MediaType


class UploadRules:
    """Size, encoding and shape of datasets and corpora.

    A failed rule raises InvalidInputError with the line number, so the
    user can find the bad row in an editor. Content that is not the named
    kind of file (an archive, a program, a pickle, a PDF with active
    content) raises UnsafeFileError (UploadGuard).
    """

    MAX_BYTES: ClassVar[int] = UploadReader.MAX_BYTES
    MAX_ROWS: ClassVar[int] = 20_000
    PDF_MAGIC: ClassVar[bytes] = b"%PDF-"
    SUFFIXES: ClassVar[dict[AssetKind, dict[str, MediaType]]] = {
        AssetKind.DATASET: {".jsonl": MediaType.JSONL},
        AssetKind.CORPUS: {".pdf": MediaType.PDF, ".txt": MediaType.TXT},
    }

    def __init__(self, guard: UploadGuard | None = None) -> None:
        self._guard = guard or UploadGuard()

    def check(
        self,
        kind: AssetKind,
        filename: str,
        content: bytes,
        required: list[str] | None = None,
    ) -> CheckedFile:
        media_type = self.media_type(kind, filename)
        if not content:
            raise InvalidInputError("the file is empty")
        if len(content) > self.MAX_BYTES:
            raise InvalidInputError(
                f"the file has {len(content)} bytes; the limit is {self.MAX_BYTES}"
            )
        if media_type is MediaType.PDF and not content.startswith(self.PDF_MAGIC):
            raise InvalidInputError("the file is not a PDF document")
        self._guard.check(content, media_type)
        if media_type is MediaType.JSONL:
            return self.check_rows(self.parse_jsonl(content), required, content)
        if media_type is MediaType.TXT:
            self.decode(content)
        return CheckedFile(media_type=media_type, content=content, rows=None, fields=[])

    def check_rows(
        self,
        rows: list[dict[str, Any]],
        required: list[str] | None = None,
        content: bytes | None = None,
    ) -> CheckedFile:
        """Rows as one JSONL file; ``content`` when the rows came from one."""
        if not rows:
            raise InvalidInputError("the dataset has no rows")
        if len(rows) > self.MAX_ROWS:
            raise InvalidInputError(
                f"the dataset has {len(rows)} rows; the limit is {self.MAX_ROWS}"
            )
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise InvalidInputError(f"row {index} is not a JSON object")
            missing = [name for name in required or [] if name not in row]
            if missing:
                raise InvalidInputError(
                    f"row {index} has no field {', '.join(missing)}",
                    details=[{"row": index, "missing": missing}],
                )
        if content is None:
            content = self.to_jsonl(rows)
            if len(content) > self.MAX_BYTES:
                raise InvalidInputError(f"the dataset is over {self.MAX_BYTES} bytes")
        return CheckedFile(
            media_type=MediaType.JSONL,
            content=content,
            rows=len(rows),
            fields=self.common_fields(rows),
        )

    def media_type(self, kind: AssetKind, filename: str) -> MediaType:
        allowed = self.SUFFIXES[kind]
        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix not in allowed:
            raise InvalidInputError(
                f"a {kind.value} must be a {' or '.join(sorted(allowed))} file"
            )
        return allowed[suffix]

    def parse_jsonl(self, content: bytes) -> list[dict[str, Any]]:
        rows = []
        for number, line in enumerate(self.decode(content).splitlines(), start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise InvalidInputError(
                    f"line {number} is not valid JSON: {error.msg}",
                    details=[{"line": number}],
                ) from None
        return rows

    @staticmethod
    def decode(content: bytes) -> str:
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            raise InvalidInputError("the file is not UTF-8 text") from None

    @staticmethod
    def to_jsonl(rows: list[dict[str, Any]]) -> bytes:
        lines = (json.dumps(row, ensure_ascii=False) for row in rows)
        return ("\n".join(lines) + "\n").encode("utf-8")

    @staticmethod
    def common_fields(rows: list[dict[str, Any]]) -> list[str]:
        """Keys of the first row that every row has, in the first row's order."""
        keys = list(rows[0])
        for row in rows[1:]:
            keys = [key for key in keys if key in row]
        return keys
