"""Trace import over the API: upload, map, review, accept."""

import json
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from gate_setup import PASSWORD, GateStudio
from studio_client import StudioTestClient
from test_assets import Jsonl
from test_trace_import import OtlpFile

IMPORTS = "/api/v1/imports"
SUPPORT = {"project": "support"}


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TraceFiles:
    LANGFUSE: ClassVar[list[dict]] = [
        {
            "id": "lf-1",
            "input": {"messages": [{"role": "user", "content": "Refund on day 3?"}]},
            "output": "yes",
            "metadata": {"expected": "refund"},
        },
        {"id": "lf-2", "input": "Where is my order?", "output": "on the way"},
        {"input": "no id"},
    ]

    @classmethod
    def langfuse(cls) -> bytes:
        return json.dumps(cls.LANGFUSE).encode()

    @staticmethod
    def otel() -> bytes:
        return OtlpFile.document(
            OtlpFile.span(
                "s1",
                {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.request.model": "llama3.2:3b",
                    "gen_ai.input.messages": json.dumps(
                        [{"role": "user", "parts": [{"type": "text", "content": "Hi"}]}]
                    ),
                    "gen_ai.output.messages": json.dumps(
                        [
                            {
                                "role": "assistant",
                                "parts": [{"type": "text", "content": "Hello"}],
                            }
                        ]
                    ),
                },
            )
        )

    @staticmethod
    def jsonl() -> bytes:
        return Jsonl.of([{"id": "j1", "question": "Hi", "label": "greeting"}])


class TestImports:
    MAPPING: ClassVar[dict] = {
        "fields": {"text": "last_user", "label": "metadata.expected"}
    }

    def upload(self, client, content=None, trace_format="langfuse", params=SUPPORT):
        return client.post(
            IMPORTS,
            params=params,
            data={"format": trace_format},
            files={"file": ("traces.json", content or TraceFiles.langfuse())},
        )

    def mapped(self, gates) -> tuple[int, list[dict]]:
        imported = self.upload(gates.admin).json()
        response = gates.admin.put(
            f"{IMPORTS}/{imported['id']}/mapping", json=self.MAPPING
        )
        assert response.status_code == 200, response.text
        candidates = gates.admin.get(f"{IMPORTS}/{imported['id']}/candidates").json()
        return imported["id"], candidates

    def test_upload_reads_the_records_and_offers_paths(self, gates):
        response = self.upload(gates.admin)

        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["project"], body["format"]) == ("support", "langfuse")
        assert (body["records"], body["skipped"]) == (2, 1)
        assert body["skipped_records"][0]["position"] == 3
        assert {"last_user", "output", "metadata.expected"} <= set(body["paths"])
        assert [s["trace_id"] for s in body["samples"]] == ["lf-1", "lf-2"]
        assert body["mapping"] is None
        assert gates.admin.get(f"{IMPORTS}/{body['id']}").json()["records"] == 2

    def test_mapping_makes_candidates_and_names_empty_fields(self, gates):
        import_id, candidates = self.mapped(gates)

        assert [(c["trace_id"], c["missing"]) for c in candidates] == [
            ("lf-1", []),
            ("lf-2", ["label"]),
        ]
        assert candidates[0]["fields"] == {
            "text": "Refund on day 3?",
            "label": "refund",
        }
        record = gates.admin.get(f"{IMPORTS}/{import_id}").json()
        assert record["counts"] == {"pending": 2, "accepted": 0, "rejected": 0}
        assert record["mapping"] == self.MAPPING

    def test_an_empty_field_blocks_accept_until_it_is_filled(self, gates):
        import_id, candidates = self.mapped(gates)
        ids = [c["id"] for c in candidates]
        accept = {"candidate_ids": ids, "new_dataset_name": "from-traces"}

        refused = gates.admin.post(f"{IMPORTS}/{import_id}/accept", json=accept)
        edited = gates.admin.patch(
            f"/api/v1/candidates/{ids[1]}",
            json={"fields": {"text": "Where is my order?", "label": "shipping"}},
        )
        accepted = gates.admin.post(
            f"{IMPORTS}/{import_id}/accept", json=accept | {"suite": "tickets"}
        )

        assert refused.status_code == 422
        assert "no value for label" in refused.json()["error"]["message"]
        assert edited.json()["missing"] == []
        assert accepted.status_code == 201, accepted.text
        result = accepted.json()
        assert (result["number"], result["accepted"]) == (1, 2)
        rows = gates.admin.get(
            f"/api/v1/assets/{result['asset_id']}/versions/1/rows"
        ).json()["rows"]
        assert [row["label"] for row in rows] == ["refund", "shipping"]
        done = gates.admin.get(
            f"{IMPORTS}/{import_id}/candidates", params={"status": "accepted"}
        ).json()
        assert len(done) == 2 and done[0]["dataset_version_id"] is not None
        assert done[0]["reviewed_by"] == "admin"
        again = gates.admin.post(f"{IMPORTS}/{import_id}/accept", json=accept)
        assert again.status_code == 409
        locked = gates.admin.patch(
            f"/api/v1/candidates/{ids[0]}", json={"status": "rejected"}
        )
        assert locked.status_code == 409

    @staticmethod
    def rows(count: int) -> bytes:
        return Jsonl.of([{"text": f"t{i}", "label": "x"} for i in range(count)])

    def test_accept_into_a_dataset_adds_one_version(self, gates):
        dataset = gates.admin.post(
            "/api/v1/assets",
            params=SUPPORT,
            data={"kind": "dataset", "name": "golden"},
            files={"file": ("set.jsonl", self.rows(3))},
        ).json()
        import_id, candidates = self.mapped(gates)

        response = gates.admin.post(
            f"{IMPORTS}/{import_id}/accept",
            json={"candidate_ids": [candidates[0]["id"]], "dataset_id": dataset["id"]},
        )

        assert response.status_code == 201, response.text
        assert response.json()["number"] == 2
        detail = gates.admin.get(f"/api/v1/assets/{dataset['id']}").json()
        assert detail["latest"]["rows"] == 4

    def test_a_dataset_of_another_project_is_not_found(self, gates):
        personal = gates.admin.post(
            "/api/v1/assets",
            data={"kind": "dataset", "name": "mine"},
            files={"file": ("set.jsonl", Jsonl.tickets(3))},
        ).json()
        assert personal["project"] == "admin-personal"
        import_id, candidates = self.mapped(gates)

        response = gates.admin.post(
            f"{IMPORTS}/{import_id}/accept",
            json={"candidate_ids": [candidates[0]["id"]], "dataset_id": personal["id"]},
        )

        assert response.status_code == 404

    def test_reject_and_undo(self, gates):
        _, candidates = self.mapped(gates)
        path = f"/api/v1/candidates/{candidates[0]['id']}"

        rejected = gates.admin.patch(path, json={"status": "rejected"}).json()
        undone = gates.admin.patch(path, json={"status": "pending"}).json()

        assert (rejected["status"], rejected["reviewed_by"]) == ("rejected", "admin")
        assert (undone["status"], undone["reviewed_by"]) == ("pending", None)
        wrong = gates.admin.patch(path, json={"fields": {"other": "x"}})
        assert wrong.status_code == 422

    def test_the_same_trace_twice_gives_no_second_candidate(self, gates):
        self.mapped(gates)

        imported = self.upload(gates.admin).json()
        mapped = gates.admin.put(
            f"{IMPORTS}/{imported['id']}/mapping", json=self.MAPPING
        ).json()

        assert (mapped["created"], mapped["duplicates"]) == (0, 2)

    def test_a_new_mapping_replaces_pending_candidates_only(self, gates):
        import_id, candidates = self.mapped(gates)
        gates.admin.patch(
            f"/api/v1/candidates/{candidates[0]['id']}", json={"status": "rejected"}
        )

        mapped = gates.admin.put(
            f"{IMPORTS}/{import_id}/mapping",
            json={"fields": {"text": "last_user", "label": "output"}},
        ).json()

        assert (mapped["created"], mapped["duplicates"]) == (1, 1)
        assert mapped["counts"] == {"pending": 1, "accepted": 0, "rejected": 1}
        pending = gates.admin.get(
            f"{IMPORTS}/{import_id}/candidates", params={"status": "pending"}
        ).json()
        assert pending[0]["fields"] == {
            "text": "Where is my order?",
            "label": "on the way",
        }

    @pytest.mark.parametrize(
        ("trace_format", "content", "mapping", "fields"),
        [
            (
                "otel",
                TraceFiles.otel(),
                {"text": "last_user", "label": "output"},
                {"text": "Hi", "label": "Hello"},
            ),
            (
                "jsonl",
                TraceFiles.jsonl(),
                {"text": "source.question", "label": "source.label"},
                {"text": "Hi", "label": "greeting"},
            ),
        ],
    )
    def test_otel_and_jsonl_files(self, gates, trace_format, content, mapping, fields):
        imported = self.upload(gates.admin, content, trace_format)
        assert imported.status_code == 201, imported.text
        import_id = imported.json()["id"]

        gates.admin.put(f"{IMPORTS}/{import_id}/mapping", json={"fields": mapping})

        [candidate] = gates.admin.get(f"{IMPORTS}/{import_id}/candidates").json()
        assert candidate["fields"] == fields

    def test_a_file_without_records_is_refused(self, gates):
        response = self.upload(gates.admin, b'[{"input": "no id"}]')

        assert response.status_code == 422
        assert "no trace records" in response.json()["error"]["message"]

    def test_viewer_reads_but_cannot_write_and_others_see_nothing(self, gates):
        import_id, candidates = self.mapped(gates)
        viewer = gates.users["viewer"]
        gates.admin.post("/api/v1/teams", json={"slug": "ops", "name": "Ops"})
        gates.admin.post(
            "/api/v1/users", json={"username": "olga", "password": PASSWORD}
        )
        gates.admin.put("/api/v1/teams/ops/members/olga", json={"role": "lead"})
        olga = TestClient(gates.admin.app)
        StudioTestClient.sign_in(olga, "olga", PASSWORD)

        assert viewer.get(f"{IMPORTS}/{import_id}").status_code == 200
        assert self.upload(viewer).status_code == 403
        assert (
            viewer.patch(
                f"/api/v1/candidates/{candidates[0]['id']}",
                json={"status": "rejected"},
            ).status_code
            == 403
        )
        assert olga.get(f"{IMPORTS}/{import_id}").status_code == 404
        assert olga.get(IMPORTS).json() == []
        assert (
            olga.patch(
                f"/api/v1/candidates/{candidates[0]['id']}",
                json={"status": "rejected"},
            ).status_code
            == 404
        )
