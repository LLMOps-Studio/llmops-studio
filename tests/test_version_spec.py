"""Agent version specs with saved prompts, RAG and judge; versions from runs;
gate comparison; the decision of a stage change."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from gate_setup import AGENT, PASSWORD, GateStudio
from studio_client import StudioTestClient

from llmops_studio.agents import VersionSpec
from llmops_studio.runs import VersionSpecDrafter
from llmops_studio.runs.models import RunRecord

SPEC = {"model": "good", "prompt": {"name": "triage", "template": "Ticket: {text}"}}


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class TestSpecHash:
    def test_old_spec_keeps_its_hash(self):
        old = {**SPEC, "tools": [], "params": {}}
        old["prompt"] = {"version": "1", "system": "", **old["prompt"]}
        canonical = json.dumps(old, sort_keys=True, separators=(",", ":"))

        assert (
            VersionSpec.model_validate(SPEC).content_hash()
            == hashlib.sha256(canonical.encode()).hexdigest()
        )

    @pytest.mark.parametrize(
        "extra",
        [
            {"prompt_ref": 3},
            {"rag": {"chunk_size": 300}},
            {"corpus_ref": "a" * 64},
            {"judge": "llama3.2:3b"},
        ],
    )
    def test_new_fields_change_the_hash(self, extra):
        assert (
            VersionSpec.model_validate({**SPEC, **extra}).content_hash()
            != VersionSpec.model_validate(SPEC).content_hash()
        )


class TestSpecReferences:
    def test_saved_prompt_and_corpus_are_kept(self, gates):
        support = {"project": "support"}
        prompt = gates.admin.post(
            "/api/v1/prompts",
            params=support,
            json={"name": "triage", "template": "Ticket: {text}"},
        ).json()
        corpus = gates.admin.post(
            "/api/v1/assets",
            params=support,
            data={"kind": "corpus", "name": "docs"},
            files={"file": ("doc.txt", b"Refunds within 14 days.")},
        ).json()
        spec = {
            **SPEC,
            "prompt_ref": prompt["latest"]["id"],
            "corpus_ref": corpus["latest"]["sha256"],
            "rag": {"chunk_size": 200, "chunk_overlap": 20},
            "judge": "good",
        }
        response = gates.admin.post(AGENT + "/versions", json=spec)

        assert response.status_code == 201, response.text
        saved = response.json()["spec"]
        assert saved["prompt_ref"] == prompt["latest"]["id"]
        assert saved["rag"] == {
            "chunk_size": 200,
            "chunk_overlap": 20,
            "top_k": 2,
            "embedder": "chroma-default",
        }

    @pytest.mark.parametrize(
        ("extra", "message"),
        [
            ({"prompt_ref": 999}, "prompt_ref 999"),
            ({"corpus_ref": "b" * 64}, "corpus_ref"),
        ],
    )
    def test_unknown_reference_is_422(self, gates, extra, message):
        response = gates.admin.post(AGENT + "/versions", json={**SPEC, **extra})

        assert response.status_code == 422
        assert message in response.text


class TestSpecFromRun:
    @staticmethod
    def run(nodes: list[dict]) -> RunRecord:
        return RunRecord.model_validate(
            {
                "id": "r1",
                "workflow_name": "w",
                "status": "succeeded",
                "workflow": {"name": "w", "nodes": nodes, "edges": []},
                "params": {},
                "created_at": "2026-12-09T10:00:00Z",
                "finished_at": None,
                "error": None,
                "nodes": [],
            }
        )

    def test_model_and_prompt_from_a_studio_run(self):
        draft = VersionSpecDrafter().draft(
            self.run(
                [
                    {
                        "id": "m",
                        "type": "model_ref",
                        "config": {"alias": "qwen", "temperature": 0.2},
                    },
                    {
                        "id": "p",
                        "type": "prompt_template",
                        "config": {"name": "a", "template": "Q: {q}"},
                    },
                ]
            )
        )

        assert draft.missing == []
        assert draft.spec["model"] == "qwen"
        assert draft.spec["params"] == {"temperature": 0.2, "max_tokens": 512}
        assert draft.spec["prompt"] == {"name": "a", "template": "Q: {q}"}

    def test_gate_run_uses_the_candidate(self):
        draft = VersionSpecDrafter().draft(
            self.run(
                [
                    {
                        "id": "baseline_model",
                        "type": "model_ref",
                        "config": {"alias": "old"},
                    },
                    {
                        "id": "candidate_model",
                        "type": "model_ref",
                        "config": {"alias": "new"},
                    },
                ]
            )
        )

        assert draft.spec["model"] == "new"
        assert draft.missing == ["prompt"]

    def test_rag_grid_gives_choices(self):
        draft = VersionSpecDrafter().draft(
            self.run(
                [
                    {
                        "id": "rag",
                        "type": "rag_benchmark",
                        "config": {
                            "corpus_sha256": "c" * 64,
                            "test_queries": ["q"],
                            "chunk_sizes": [200, 400],
                            "chunk_overlaps": [20],
                            "models": ["a", "b"],
                            "judge_model": "judge:1b",
                        },
                    }
                ]
            )
        )

        assert draft.spec["model"] == "a"
        assert draft.spec["rag"]["chunk_size"] == 200
        assert draft.spec["corpus_ref"] == "c" * 64
        assert draft.spec["judge"] == "judge:1b"
        assert draft.choices == {"model": ["a", "b"], "rag.chunk_size": [200, 400]}
        assert draft.missing == ["prompt"]

    def test_api_drafts_from_a_gate_run(self, gates):
        gate = gates.gate(gates.version("good"))
        response = gates.admin.get(f"/api/v1/runs/{gate['run_id']}/version-spec")

        assert response.status_code == 200
        draft = response.json()
        assert draft["missing"] == []
        assert draft["spec"]["model"] == "good"
        assert VersionSpec.model_validate(draft["spec"]).content_hash()


class TestGateComparison:
    def test_spec_and_results_side_by_side(self, gates):
        a = gates.gate(gates.version("good"))
        b_number = gates.admin.post(
            AGENT + "/versions",
            json={**SPEC, "model": "bad", "params": {"temperature": 0.3}},
        ).json()["number"]
        b = gates.gate(b_number)
        response = gates.admin.get(f"/api/v1/gates/compare?a={a['id']}&b={b['id']}")

        assert response.status_code == 200, response.text
        comparison = response.json()
        fields = {diff["field"]: (diff["a"], diff["b"]) for diff in comparison["spec"]}
        assert fields["model"] == ("good", "bad")
        assert fields["params.temperature"] == (None, 0.3)
        assert comparison["warning"] is None
        metrics = {(pair["node_id"], pair["metric"]) for pair in comparison["metrics"]}
        assert ("gate", "verdict") in metrics

    def test_unknown_gate_is_404(self, gates):
        a = gates.gate(gates.version("good"))
        assert (
            gates.admin.get(f"/api/v1/gates/compare?a={a['id']}&b=999").status_code
            == 404
        )

    def test_user_of_another_team_does_not_see_the_gates(self, gates):
        a = gates.gate(gates.version("good"))
        gates.admin.post(
            "/api/v1/users", json={"username": "other", "password": PASSWORD}
        )
        other = TestClient(gates.admin.app)
        StudioTestClient.sign_in(other, "other", PASSWORD)
        response = other.get(f"/api/v1/gates/compare?a={a['id']}&b={a['id']}")
        assert response.status_code == 404


class TestDecision:
    def test_stage_change_keeps_the_note(self, gates):
        number = gates.version("good")
        gates.gate(number)
        lead = gates.users["lead"]
        lead.post(
            f"{AGENT}/versions/{number}/stage",
            json={"stage": "candidate", "reason": "ready"},
        )
        lead.post(
            f"{AGENT}/versions/{number}/stage",
            json={"stage": "production", "reason": "match 0.95, p95 1.2 s"},
        )
        decision = gates.admin.get(f"{AGENT}/versions/{number}").json()["decision"]

        assert decision["stage"] == "production"
        assert decision["by"] == "lead"
        assert decision["reason"] == "match 0.95, p95 1.2 s"
        assert decision["override"] is False

    def test_admin_override_is_marked(self, gates):
        number = gates.version("bad")
        gates.admin.post(
            f"{AGENT}/versions/{number}/stage", json={"stage": "candidate"}
        )
        response = gates.admin.post(
            f"{AGENT}/versions/{number}/stage",
            json={"stage": "production", "reason": "incident fix"},
        )

        assert response.status_code == 200
        assert response.json()["decision"]["override"] is True

    def test_new_version_has_no_decision(self, gates):
        number = gates.version("good")
        assert gates.admin.get(f"{AGENT}/versions/{number}").json()["decision"] is None


class TestResolvedInputs:
    def test_gate_records_provider_digest_and_dataset(self, gates):
        resolved = gates.gate(gates.version("good"))["resolved"]

        assert resolved["candidate"] == {
            "name": "good",
            "provider": "ollama",
            "upstream": "good",
            "digest": "sha256:aaa",
        }
        assert resolved["baseline"] is None
        assert len(resolved["dataset_sha256"]) == 64

    def test_alias_resolves_to_its_upstream_digest(self, gates):
        number = gates.admin.post(
            AGENT + "/versions", json={**SPEC, "model": "fast"}
        ).json()["number"]
        candidate = gates.gate(number)["resolved"]["candidate"]

        assert candidate["upstream"] == "good"
        assert candidate["digest"] == "sha256:aaa"

    def test_new_digest_is_not_reused(self, gates):
        number = gates.version("good")
        first = gates.gate(number)
        assert gates.gate(number)["reused"] is True

        gates.studio.gates.resolver.gateway.digests["good"] = "sha256:ccc"
        again = gates.gate(number)

        assert again["reused"] is False
        assert again["id"] != first["id"]
        comparison = gates.admin.get(
            f"/api/v1/gates/compare?a={first['id']}&b={again['id']}"
        ).json()
        fields = {diff["field"]: (diff["a"], diff["b"]) for diff in comparison["spec"]}
        assert fields["resolved.candidate.digest"] == ("sha256:aaa", "sha256:ccc")

    def test_gateway_down_leaves_model_fields_empty(self, gates):
        gates.studio.gates.resolver.gateway = None
        resolved = gates.gate(gates.version("good"))["resolved"]

        assert resolved["candidate"] == {
            "name": "good",
            "provider": None,
            "upstream": "good",
            "digest": None,
        }


class TestPairedCheckSummary:
    def test_worse_candidate_fails_with_its_difference(self, gates):
        good = gates.version("good")
        gates.gate(good)
        gates.promote(good)
        checks = {
            check["name"]: check
            for check in gates.gate(gates.version("bad"))["summary"]["checks"]
        }
        paired = checks["vs_baseline:match"]

        assert paired["verdict"] == "FAIL"
        assert paired["threshold"] == -0.05
        assert paired["difference"] < -0.05
        assert paired["n_needed"] is None
