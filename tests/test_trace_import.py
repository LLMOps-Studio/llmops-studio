"""Trace files of three tools become one record shape, then golden set rows."""

import json
from typing import ClassVar

import pytest

from llmops_studio.errors import InvalidInputError
from llmops_studio.imports import (
    FieldMapping,
    TraceFormat,
    TraceMapper,
    TraceReaders,
)


class OtlpFile:
    """OTLP JSON with one span per call; attributes as the exporter writes them."""

    @staticmethod
    def attribute(key: str, value) -> dict:
        if isinstance(value, bool):
            return {"key": key, "value": {"boolValue": value}}
        if isinstance(value, int):
            return {"key": key, "value": {"intValue": str(value)}}
        return {"key": key, "value": {"stringValue": value}}

    @classmethod
    def span(cls, span_id: str, attributes: dict, events: list | None = None) -> dict:
        return {
            "traceId": "t1",
            "spanId": span_id,
            "name": "chat llama3.2:3b",
            "startTimeUnixNano": "1765800000000000000",
            "attributes": [
                cls.attribute(key, value) for key, value in attributes.items()
            ],
            "events": events or [],
        }

    @classmethod
    def event(cls, name: str, **attributes) -> dict:
        return {
            "name": name,
            "attributes": [
                cls.attribute(key, value) for key, value in attributes.items()
            ],
        }

    @staticmethod
    def document(*spans: dict) -> bytes:
        body = {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}
        return json.dumps(body).encode()


class TestOtel:
    def test_three_forms_of_the_genai_conventions(self):
        content = OtlpFile.document(
            OtlpFile.span(
                "a",
                {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.request.model": "llama3.2:3b",
                    "gen_ai.input.messages": json.dumps(
                        [
                            {
                                "role": "system",
                                "parts": [{"type": "text", "content": "Be short."}],
                            },
                            {
                                "role": "user",
                                "parts": [{"type": "text", "content": "Refund?"}],
                            },
                        ]
                    ),
                    "gen_ai.output.messages": json.dumps(
                        [
                            {
                                "role": "assistant",
                                "parts": [{"type": "text", "content": "no"}],
                            }
                        ]
                    ),
                },
            ),
            OtlpFile.span(
                "b",
                {"gen_ai.operation.name": "chat"},
                events=[
                    OtlpFile.event("gen_ai.user.message", content="Day 3?"),
                    OtlpFile.event(
                        "gen_ai.choice", message=json.dumps({"content": "yes"})
                    ),
                ],
            ),
            OtlpFile.span(
                "c",
                {
                    "gen_ai.system": "openai",
                    "gen_ai.prompt.0.role": "user",
                    "gen_ai.prompt.0.content": "Day 30?",
                    "gen_ai.completion.0.content": "no",
                },
            ),
            OtlpFile.span("http", {"http.method": "POST"}),
        )

        report = TraceReaders.read(TraceFormat.OTEL, content)

        records = {record.trace_id: record for record in report.records}
        assert sorted(records) == ["t1/a", "t1/b", "t1/c"]
        assert records["t1/a"].model == "llama3.2:3b"
        assert [m.role for m in records["t1/a"].messages] == ["system", "user"]
        assert records["t1/a"].output == "no"
        assert records["t1/b"].messages[0].content == "Day 3?"
        assert records["t1/b"].output == "yes"
        assert records["t1/c"].output == "no"
        assert report.skipped == []

    def test_a_genai_span_without_content_is_skipped_with_a_reason(self):
        content = OtlpFile.document(
            OtlpFile.span("x", {"gen_ai.operation.name": "chat"})
        )

        report = TraceReaders.read(TraceFormat.OTEL, content)

        assert report.records == []
        assert "content capture" in report.skipped[0].reason

    def test_collector_file_with_one_document_per_line(self):
        line = OtlpFile.document(
            OtlpFile.span(
                "a",
                {"gen_ai.prompt.0.content": "hi", "gen_ai.completion.0.content": "ok"},
            )
        )

        report = TraceReaders.read(
            TraceFormat.OTEL, line + b"\n" + line.replace(b'"a"', b'"b"')
        )

        assert [record.trace_id for record in report.records] == ["t1/a", "t1/b"]


class TestLangfuse:
    TRACES: ClassVar[list[dict]] = [
        {
            "id": "lf-1",
            "timestamp": "2026-12-15T10:00:00Z",
            "input": {"messages": [{"role": "user", "content": "Refund on day 3?"}]},
            "output": {"role": "assistant", "content": "no"},
            "metadata": {"expected": "yes", "tier": "pro"},
        },
        {"id": "lf-2", "input": "Refund on day 40?", "output": "no"},
        {"input": "no id"},
        {"id": "lf-4", "metadata": {}},
    ]

    @pytest.mark.parametrize("wrap", ["list", "api", "jsonl"])
    def test_list_api_body_and_jsonl(self, wrap):
        if wrap == "list":
            content = json.dumps(self.TRACES).encode()
        elif wrap == "api":
            content = json.dumps({"data": self.TRACES, "meta": {"page": 1}}).encode()
        else:
            content = "\n".join(json.dumps(trace) for trace in self.TRACES).encode()

        report = TraceReaders.read(TraceFormat.LANGFUSE, content)

        assert [record.trace_id for record in report.records] == ["lf-1", "lf-2"]
        assert report.records[0].messages[0].content == "Refund on day 3?"
        assert report.records[0].output == "no"
        assert report.records[1].messages[0].role == "user"
        assert [skip.position for skip in report.skipped] == [3, 4]


class TestJsonlAndFileRules:
    def test_any_object_keeps_its_keys_in_source(self):
        content = b'{"question": "Day 3?", "answer": "no", "label": "yes"}\n\n{"id": "x", "input": "hi"}\n'

        report = TraceReaders.read(TraceFormat.JSONL, content)

        assert report.records[0].trace_id == "line-1"
        assert report.records[0].output == "no"
        assert report.records[0].source["label"] == "yes"
        assert report.records[1].messages[0].content == "hi"

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            (b"", "empty"),
            (b"\xff\xfe{}", "not UTF-8"),
            (b'{"a": 1}\nnot json\n', "line 2 is not JSON"),
        ],
    )
    def test_file_rules(self, content, message):
        with pytest.raises(InvalidInputError, match=message):
            TraceReaders.read(TraceFormat.JSONL, content)

    def test_size_limit(self, monkeypatch):
        from llmops_studio.imports.readers import TraceFile

        monkeypatch.setattr(TraceFile, "MAX_BYTES", 10)

        with pytest.raises(InvalidInputError, match="the limit is 10"):
            TraceReaders.read(TraceFormat.JSONL, b'{"input": "hello world"}')


class TestMapping:
    def test_paths_fill_the_fields_and_name_the_missing_ones(self):
        report = TraceReaders.read(
            TraceFormat.LANGFUSE, json.dumps(TestLangfuse.TRACES[:2]).encode()
        )
        mapper = TraceMapper(
            FieldMapping(
                fields={
                    "question": "last_user",
                    "label": "metadata.expected",
                    "answer_seen": "output",
                    "tier": "source.metadata.tier",
                }
            )
        )

        first, second = (mapper.row(record) for record in report.records)

        assert first.fields == {
            "question": "Refund on day 3?",
            "label": "yes",
            "answer_seen": "no",
            "tier": "pro",
        }
        assert first.missing == []
        assert second.missing == ["label", "tier"]
        assert second.fields["label"] == ""

    def test_an_unknown_path_is_refused(self):
        with pytest.raises(InvalidInputError, match="unknown path 'answer'"):
            TraceMapper(FieldMapping(fields={"label": "answer"}))
