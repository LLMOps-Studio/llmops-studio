import json

import pytest
from gate_setup import GateStudio

from llmops_studio.cli import AgentTarget, Cli, CliError, StudioClient

SPEC = """
model: {model}
prompt:
  name: triage
  template: "Ticket: {{text}}"
"""


@pytest.fixture
def cli(tmp_path):
    """A CLI that calls the test studio with a bearer API key of the lead."""
    with GateStudio.open(tmp_path) as setup:
        key = setup.users["lead"].post("/api/v1/me/api-keys", json={"name": "ci"})
        # The client that started the app: runs that its requests start go
        # on in the app's event loop. A client that did not start the app
        # runs each request in a short-lived loop, which ends the run.
        http = setup.admin
        http.cookies.clear()
        del http.headers["X-CSRF-Token"]
        http.headers["Authorization"] = f"Bearer {key.json()['key']}"
        yield Cli(StudioClient(http, poll_s=0.05)), setup, tmp_path


class CliRun:
    @staticmethod
    def spec(folder, model: str) -> str:
        path = folder / f"{model}.yaml"
        path.write_text(SPEC.format(model=model), encoding="utf-8")
        return str(path)


class TestGateCommand:
    def test_spec_is_registered_and_gated(self, cli, capsys):
        command, _, folder = cli
        spec = CliRun.spec(folder, "good")
        code = command.main(
            ["gate", "support/triage", "--spec", spec, "--suite", "tickets"]
        )

        out, err = capsys.readouterr()
        assert code == 0
        assert "support/triage@v1 (new" in err
        assert out.startswith("## Release gate: support/triage@v1 — PASS")

    def test_regression_exits_1_with_json_report(self, cli, capsys, tmp_path):
        command, setup, folder = cli
        good = CliRun.spec(folder, "good")
        command.main(["gate", "support/triage", "--spec", good, "--suite", "tickets"])
        assert setup.promote(1) == 200
        capsys.readouterr()

        report = tmp_path / "report.json"
        code = command.main(
            [
                "gate",
                "support/triage",
                "--spec",
                CliRun.spec(folder, "bad"),
                "--suite",
                "tickets",
                "--format",
                "json",
                "--output",
                str(report),
            ]
        )
        body = json.loads(capsys.readouterr().out)
        assert code == 1
        assert body["gate"]["verdict"] == "FAIL"
        assert body["gate"]["baseline"] == "support/triage@v1"
        assert json.loads(report.read_text()) == body

    def test_same_spec_reuses_the_result(self, cli, capsys):
        command, setup, folder = cli
        spec = CliRun.spec(folder, "good")
        args = ["gate", "support/triage", "--spec", spec, "--suite", "tickets"]
        command.main(args)
        calls = setup.models.calls
        capsys.readouterr()

        assert command.main(args) == 0
        err = capsys.readouterr().err
        assert "unchanged" in err and "result reused" in err
        assert setup.models.calls == calls

    def test_broken_model_exits_2(self, cli):
        command, _, folder = cli
        spec = CliRun.spec(folder, "down")
        code = command.main(
            ["gate", "support/triage", "--spec", spec, "--suite", "tickets"]
        )
        assert code == 2

    def test_api_errors_exit_2_with_the_message(self, cli, capsys):
        command, _, _ = cli
        assert command.main(["gate", "support/triage@v9", "--suite", "tickets"]) == 2
        assert "has no version 9" in capsys.readouterr().err
        assert command.main(["gate", "support/triage"]) == 2


class TestAgentTarget:
    def test_parse(self):
        assert AgentTarget.parse("support/refund-bot@v12").number == 12
        assert AgentTarget.parse("support/refund-bot").number is None

    def test_the_prefix_is_the_project(self):
        """A team with more projects: the old team address answers 409,
        so the target always goes to the project address."""
        target = AgentTarget.parse("refunds/refund-bot@v2")
        assert target.path == "/api/v1/agents/refund-bot"
        assert target.params == {"project": "refunds"}
        assert AgentTarget.parse("refund-bot", project="refunds") == target.model_copy(
            update={"number": None}
        )

    def test_a_prefix_and_another_project_are_refused(self):
        with pytest.raises(CliError, match="--project names 'other'"):
            AgentTarget.parse("refunds/refund-bot", project="other")

    @pytest.mark.parametrize("text", ["support", "Support/x", "a/b@3", "a/b/c"])
    def test_invalid(self, text):
        with pytest.raises(CliError):
            AgentTarget.parse(text)
