"""Models of a trace import: the records that a file gives, before they are
mapped to the fields of a golden set."""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TraceFormat(str, Enum):
    # One JSON object per line, any keys.
    JSONL = "jsonl"
    # Traces exported from Langfuse: a JSON list, {"data": [...]} or JSONL.
    LANGFUSE = "langfuse"
    # OTLP JSON of an OpenTelemetry collector, with the GenAI conventions.
    OTEL = "otel"


class TraceMessage(BaseModel):
    role: str
    content: str


class TraceRecord(BaseModel):
    """One model call of a trace, in one shape for every format.

    ``source`` is the record as the file has it, so a mapping can name any
    of its fields (e.g. ``source.metadata.expected``).
    """

    trace_id: str
    model: str | None = None
    timestamp: str | None = None
    messages: list[TraceMessage] = Field(default_factory=list)
    output: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    source: dict[str, Any] = Field(default_factory=dict)


class SkippedRecord(BaseModel):
    # The 1-based position of the record in the file (a line for JSONL).
    position: int
    reason: str


class TraceReadReport(BaseModel):
    format: TraceFormat
    records: list[TraceRecord]
    skipped: list[SkippedRecord]


class FieldMapping(BaseModel):
    """Target field of the golden set → path in a trace record.

    Paths: ``last_user``, ``first_user``, ``system``, ``output``, ``model``,
    ``trace_id``, ``metadata.<key>`` and ``source.<key>[.<key>|.<index>]``.
    """

    fields: dict[str, str] = Field(min_length=1)


class MappedRow(BaseModel):
    trace_id: str
    fields: dict[str, Any]
    # Target fields whose path gave no value; the user fills them in review.
    missing: list[str]
