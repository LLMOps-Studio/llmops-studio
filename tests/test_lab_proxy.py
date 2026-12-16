"""Lab calls through the studio: S8 (a viewer reads, does not run), S11
(files of the selected project only), S20 (the provider of the model)."""

import json

import httpx
import pytest
from studio_client import StudioTestClient
from team_world import Team

SUPPORT = {"project": "support"}


class FakeLabs:
    """Answers every lab call with what it got."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        return httpx.Response(
            200,
            json={"path": request.url.path, "query": str(request.url.query, "utf-8")},
        )


@pytest.fixture
def world(tmp_path):
    with StudioTestClient.admin(tmp_path) as (admin, studio):
        labs = FakeLabs()
        studio.lab_proxy._client = httpx.AsyncClient(
            transport=httpx.MockTransport(labs.handle)
        )
        team = Team(admin)
        yield team, labs, studio


class TestLabProxy:
    def test_engineer_runs_a_lab_call(self, world):
        team, labs, _ = world
        team.give("support", "can", "engineer")

        response = team["can"].post(
            "/api/v1/labs/prompt/run",
            params={**SUPPORT, "n": "5"},
            json={"prompt": "Hi", "model": "mock"},
        )
        assert response.status_code == 200
        assert response.json() == {"path": "/run", "query": "n=5"}
        assert json.loads(labs.calls[0].content) == {"prompt": "Hi", "model": "mock"}

    def test_viewer_reads_but_does_not_run(self, world):
        """S8."""
        team, labs, _ = world
        team.give("support", "can", "viewer")
        can = team["can"]

        assert can.get("/api/v1/labs/prompt/health", params=SUPPORT).status_code == 200
        run = can.post("/api/v1/labs/prompt/run", params=SUPPORT, json={"prompt": "Hi"})
        assert run.status_code == 403
        assert len(labs.calls) == 1

    def test_file_of_another_project_is_refused(self, world):
        """S11."""
        team, labs, _ = world
        response = team["lena"].post(
            "/api/v1/labs/rag/query",
            params=SUPPORT,
            json={"question": "?", "corpus_sha256": "f" * 64},
        )
        assert response.status_code == 403
        assert labs.calls == []

    def test_provider_of_another_project_is_refused(self, world):
        """S20, lab side."""
        team, labs, studio = world
        studio.providers._providers = {"groq-fast": "groq"}
        studio.providers._providers_at = float("inf")
        team.admin.put(
            "/api/v1/admin/provider-access/groq", json={"projects": ["triage"]}
        )

        response = team["lena"].post(
            "/api/v1/labs/prompt/run", params=SUPPORT, json={"model": "groq-fast"}
        )
        assert response.status_code == 403
        assert labs.calls == []

    def test_unknown_lab_and_hidden_project(self, world):
        team, _, _ = world
        assert (
            team["lena"].get("/api/v1/labs/nope/health", params=SUPPORT).status_code
            == 404
        )
        assert (
            team["burak"].get("/api/v1/labs/rag/health", params=SUPPORT).status_code
            == 404
        )
