"""A deployment without a lab: the status says so and a run that needs it is
refused before it starts."""

import asyncio

from node_fakes import FakeLabDirectory
from studio_client import StudioTestClient

from evenbeam.client.lab_directory import LabDirectory

REVIEW_RUN = {
    "workflow": {
        "name": "review only",
        "nodes": [
            {
                "id": "review",
                "type": "code_review",
                "config": {"code_snippet": "print(1)"},
            }
        ],
        "edges": [],
    }
}


class TestLabInstall:
    def test_status_lists_each_lab_with_its_profile(self, tmp_path):
        labs = FakeLabDirectory({"prompt"})
        with StudioTestClient.admin(tmp_path, labs=labs) as (client, _):
            status = client.get("/api/v1/system/status").json()

        by_name = {lab["name"]: lab for lab in status["labs"]}
        assert by_name["prompt"]["installed"] is True
        assert by_name["review"] == {
            "name": "review",
            "profile": "lab-review",
            "installed": False,
            "healthy": False,
            "off": False,
        }

    def test_run_with_a_missing_lab_is_refused(self, tmp_path):
        labs = FakeLabDirectory({"prompt"})
        with StudioTestClient.admin(tmp_path, labs=labs) as (client, _):
            response = client.post("/api/v1/runs", json=REVIEW_RUN)

        assert response.status_code == 422
        assert "the review lab (profile lab-review)" in response.text
        assert "make up" in response.text

    def test_name_that_does_not_resolve_is_not_installed(self):
        directory = LabDirectory(
            {
                "review": "http://no-such-lab.invalid:8000",
                "prompt": "http://localhost:1",
            }
        )

        assert asyncio.run(directory.missing({"review", "prompt"})) == ["review"]

    def test_installed_lab_without_health_is_not_healthy(self):
        directory = LabDirectory({"prompt": "http://localhost:1"})

        (status,) = asyncio.run(directory.statuses())

        assert (status.installed, status.healthy, status.profile) == (
            True,
            False,
            "lab-prompt",
        )
