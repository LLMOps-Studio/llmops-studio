"""Readers of trace files: JSONL, a Langfuse export and OTLP JSON.

Each reader turns the objects of a file into TraceRecord rows. A record that
the reader cannot use is skipped and counted with its position and reason;
the other records continue. Only a file that breaks the file rules (size,
encoding, not JSON) raises InvalidInputError.
"""

import json
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from llmops_studio.errors import InvalidInputError
from llmops_studio.uploads.reader import UploadReader

from .models import (
    SkippedRecord,
    TraceFormat,
    TraceMessage,
    TraceReadReport,
    TraceRecord,
)


class TraceFile:
    """The JSON objects of an uploaded file, with their positions.

    A file is one JSON document (an object or a list of objects) or JSONL
    (one object per line). Limits are the limits of a dataset upload.
    """

    MAX_BYTES: ClassVar[int] = UploadReader.MAX_BYTES
    MAX_RECORDS: ClassVar[int] = 20_000

    @classmethod
    def objects(cls, content: bytes) -> list[tuple[int, Any]]:
        if not content.strip():
            raise InvalidInputError("the file is empty")
        if len(content) > cls.MAX_BYTES:
            raise InvalidInputError(
                f"the file has {len(content)} bytes; the limit is {cls.MAX_BYTES}"
            )
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise InvalidInputError(
                f"the file is not UTF-8 (byte {error.start})"
            ) from None
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            return cls.lines(text)
        items = document if isinstance(document, list) else [document]
        return list(enumerate(items, start=1))

    @classmethod
    def lines(cls, text: str) -> list[tuple[int, Any]]:
        objects = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                objects.append((number, json.loads(line)))
            except json.JSONDecodeError as error:
                raise InvalidInputError(
                    f"line {number} is not JSON: {error.msg}"
                ) from None
        return objects


class MessageReader:
    """Chat messages in the shapes that tracing tools write.

    - a string: one user message;
    - OpenAI style: ``{"role", "content"}``, the content a string or a list
      of parts with ``text``;
    - OTel GenAI style: ``{"role", "parts": [{"type": "text", "content"}]}``;
    - an object with ``messages``.
    """

    @classmethod
    def messages(cls, value: Any) -> list[TraceMessage]:
        if value is None:
            return []
        if isinstance(value, str):
            return [TraceMessage(role="user", content=value)]
        if isinstance(value, dict):
            if isinstance(value.get("messages"), list):
                return cls.messages(value["messages"])
            message = cls.message(value)
            return [] if message is None else [message]
        if isinstance(value, list):
            found = [cls.message(item) for item in value]
            return [message for message in found if message is not None]
        return []

    @classmethod
    def message(cls, item: Any) -> TraceMessage | None:
        if not isinstance(item, dict) or "role" not in item:
            return None
        text = cls.text(item.get("content"))
        if text is None:
            text = cls.text(item.get("parts"))
        if text is None:
            return None
        return TraceMessage(role=str(item["role"]), content=text)

    @classmethod
    def text(cls, value: Any) -> str | None:
        """The text of a content value: a string, or the text parts of a list."""
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            parts = []
            for part in value:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict):
                    piece = part.get("text", part.get("content"))
                    if isinstance(piece, str):
                        parts.append(piece)
            return "".join(parts) if parts else None
        return None

    @classmethod
    def output(cls, value: Any) -> str | None:
        """The answer text of an output value: a string, a message, a list
        of messages or choices, or an object with ``content``."""
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            if "choices" in value:
                return cls.output(value["choices"])
            if "message" in value:
                return cls.output(value["message"])
            text = cls.text(value.get("content"))
            if text is None:
                text = cls.text(value.get("parts"))
            return text
        if isinstance(value, list) and value:
            return cls.output(value[0])
        return None


class TraceReader(ABC):
    format: ClassVar[TraceFormat]

    def read(self, content: bytes) -> TraceReadReport:
        records: list[TraceRecord] = []
        skipped: list[SkippedRecord] = []
        for position, item in TraceFile.objects(content):
            if not isinstance(item, dict):
                skipped.append(
                    SkippedRecord(position=position, reason="not a JSON object")
                )
                continue
            for record in self.records(position, item, skipped):
                records.append(record)
                if len(records) > TraceFile.MAX_RECORDS:
                    raise InvalidInputError(
                        f"the file has more than {TraceFile.MAX_RECORDS} records"
                    )
        return TraceReadReport(format=self.format, records=records, skipped=skipped)

    @abstractmethod
    def records(
        self, position: int, item: dict[str, Any], skipped: list[SkippedRecord]
    ) -> list[TraceRecord]:
        """The records of one object of the file; a bad one goes to ``skipped``."""


class JsonlTraceReader(TraceReader):
    """Any JSON objects. The messages come from ``messages`` or ``input``,
    the answer from ``output`` or ``answer``; every key stays in ``source``."""

    format = TraceFormat.JSONL
    ID_KEYS: ClassVar[tuple[str, ...]] = ("id", "trace_id", "traceId")

    def records(
        self, position: int, item: dict[str, Any], skipped: list[SkippedRecord]
    ) -> list[TraceRecord]:
        trace_id = next((str(item[key]) for key in self.ID_KEYS if item.get(key)), None)
        messages = MessageReader.messages(item.get("messages", item.get("input")))
        output = MessageReader.output(item.get("output", item.get("answer")))
        return [
            TraceRecord(
                trace_id=trace_id or f"line-{position}",
                model=item.get("model"),
                timestamp=item.get("timestamp"),
                messages=messages,
                output=output,
                metadata=(
                    item.get("metadata")
                    if isinstance(item.get("metadata"), dict)
                    else {}
                ),
                source=item,
            )
        ]


class LangfuseTraceReader(TraceReader):
    """Traces or generations exported from Langfuse.

    A file is a list of traces, the body of the public API
    (``{"data": [...]}``) or JSONL. A trace needs ``id``; ``input`` and
    ``output`` are read as messages and the answer.
    """

    format = TraceFormat.LANGFUSE

    def read(self, content: bytes) -> TraceReadReport:
        objects = TraceFile.objects(content)
        if len(objects) == 1 and isinstance(objects[0][1], dict):
            data = objects[0][1].get("data")
            if isinstance(data, list):
                body = json.dumps(data).encode()
                return super().read(body)
        return super().read(content)

    def records(
        self, position: int, item: dict[str, Any], skipped: list[SkippedRecord]
    ) -> list[TraceRecord]:
        if not item.get("id"):
            skipped.append(
                SkippedRecord(position=position, reason="the trace has no id")
            )
            return []
        messages = MessageReader.messages(item.get("input"))
        output = MessageReader.output(item.get("output"))
        if not messages and output is None:
            skipped.append(
                SkippedRecord(
                    position=position, reason="the trace has no input and no output"
                )
            )
            return []
        metadata = item.get("metadata")
        return [
            TraceRecord(
                trace_id=str(item["id"]),
                model=item.get("model"),
                timestamp=item.get("timestamp") or item.get("startTime"),
                messages=messages,
                output=output,
                metadata=metadata if isinstance(metadata, dict) else {},
                source=item,
            )
        ]


class OtlpAttributes:
    """The ``attributes`` list of OTLP JSON as a plain dict."""

    @classmethod
    def to_dict(cls, attributes: Any) -> dict[str, Any]:
        if not isinstance(attributes, list):
            return {}
        result = {}
        for attribute in attributes:
            if isinstance(attribute, dict) and "key" in attribute:
                result[attribute["key"]] = cls.value(attribute.get("value"))
        return result

    @classmethod
    def value(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        for key in ("stringValue", "boolValue", "doubleValue"):
            if key in value:
                return value[key]
        if "intValue" in value:
            return int(value["intValue"])
        if "arrayValue" in value:
            return [cls.value(item) for item in value["arrayValue"].get("values", [])]
        if "kvlistValue" in value:
            return cls.to_dict(value["kvlistValue"].get("values", []))
        return None


class OtelTraceReader(TraceReader):
    """GenAI spans of OTLP JSON (``resourceSpans``), one record per span.

    The messages come from one of three forms of the GenAI conventions:

    - attributes ``gen_ai.input.messages`` and ``gen_ai.output.messages``;
    - events ``gen_ai.<role>.message`` and ``gen_ai.choice``;
    - indexed attributes ``gen_ai.prompt.<i>.*`` and ``gen_ai.completion.<i>.*``.

    A span without a ``gen_ai.`` attribute (e.g. an HTTP span) is not a
    model call and is passed over without a skip entry.
    """

    format = TraceFormat.OTEL
    MESSAGE_EVENTS: ClassVar[dict[str, str]] = {
        "gen_ai.system.message": "system",
        "gen_ai.user.message": "user",
        "gen_ai.assistant.message": "assistant",
        "gen_ai.tool.message": "tool",
    }

    def records(
        self, position: int, item: dict[str, Any], skipped: list[SkippedRecord]
    ) -> list[TraceRecord]:
        records = []
        for resource in item.get("resourceSpans", []):
            for scope in resource.get("scopeSpans", []):
                for span in scope.get("spans", []):
                    record = self.record(position, span, skipped)
                    if record is not None:
                        records.append(record)
        return records

    def record(
        self, position: int, span: dict[str, Any], skipped: list[SkippedRecord]
    ) -> TraceRecord | None:
        attributes = OtlpAttributes.to_dict(span.get("attributes"))
        if not any(key.startswith("gen_ai.") for key in attributes):
            return None
        events = span.get("events") or []
        messages = self.input_messages(attributes, events)
        output = self.output_text(attributes, events)
        span_id = f"{span.get('traceId', '')}/{span.get('spanId', '')}"
        if not messages and output is None:
            skipped.append(
                SkippedRecord(
                    position=position,
                    reason=f"span {span_id} has no GenAI messages (content capture may be off)",
                )
            )
            return None
        return TraceRecord(
            trace_id=span_id,
            model=attributes.get("gen_ai.response.model")
            or attributes.get("gen_ai.request.model"),
            timestamp=span.get("startTimeUnixNano"),
            messages=messages,
            output=output,
            metadata=attributes,
            source={"name": span.get("name"), "attributes": attributes},
        )

    def input_messages(
        self, attributes: dict[str, Any], events: list[dict[str, Any]]
    ) -> list[TraceMessage]:
        structured = self.json_value(attributes.get("gen_ai.input.messages"))
        if structured is not None:
            return MessageReader.messages(structured)
        from_events = []
        for event in events:
            role = self.MESSAGE_EVENTS.get(event.get("name", ""))
            if role is None:
                continue
            event_attributes = OtlpAttributes.to_dict(event.get("attributes"))
            text = MessageReader.text(self.json_value(event_attributes.get("content")))
            if text is not None:
                from_events.append(TraceMessage(role=role, content=text))
        if from_events:
            return from_events
        return self.indexed(attributes, "gen_ai.prompt")

    def output_text(
        self, attributes: dict[str, Any], events: list[dict[str, Any]]
    ) -> str | None:
        structured = self.json_value(attributes.get("gen_ai.output.messages"))
        if structured is not None:
            return MessageReader.output(structured)
        for event in events:
            if event.get("name") != "gen_ai.choice":
                continue
            event_attributes = OtlpAttributes.to_dict(event.get("attributes"))
            message = self.json_value(event_attributes.get("message"))
            text = MessageReader.output(message) if message is not None else None
            if text is None:
                text = MessageReader.text(event_attributes.get("content"))
            if text is not None:
                return text
        completions = self.indexed(attributes, "gen_ai.completion")
        return completions[0].content if completions else None

    @staticmethod
    def indexed(attributes: dict[str, Any], prefix: str) -> list[TraceMessage]:
        messages = []
        index = 0
        while f"{prefix}.{index}.content" in attributes:
            role = attributes.get(f"{prefix}.{index}.role", "user")
            messages.append(
                TraceMessage(
                    role=str(role), content=str(attributes[f"{prefix}.{index}.content"])
                )
            )
            index += 1
        return messages

    @staticmethod
    def json_value(value: Any) -> Any:
        """A value that may be JSON text (OTLP keeps structured data as strings)."""
        if isinstance(value, str):
            stripped = value.strip()
            if stripped[:1] in ("[", "{"):
                try:
                    return json.loads(stripped)
                except json.JSONDecodeError:
                    return value
        return value


class TraceReaders:
    READERS: ClassVar[dict[TraceFormat, type[TraceReader]]] = {
        TraceFormat.JSONL: JsonlTraceReader,
        TraceFormat.LANGFUSE: LangfuseTraceReader,
        TraceFormat.OTEL: OtelTraceReader,
    }

    @classmethod
    def read(cls, trace_format: TraceFormat, content: bytes) -> TraceReadReport:
        return cls.READERS[trace_format]().read(content)
