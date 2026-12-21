"""``evenbeam``: register agent versions and run release gates from CI.

    evenbeam gate support/refund-bot --spec agent.yaml --suite chat
    evenbeam gate support/refund-bot@v3 --format json

Settings: STUDIO_URL (default http://localhost:8000) and STUDIO_API_KEY.
Exit code: 0 PASS, 1 FAIL or NOT_ENOUGH_DATA, 2 the gate could not decide.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from .client import StudioClient
from .errors import CliError
from .models import AgentTarget, GateOutcome


class GateCommand:
    def __init__(self, client: StudioClient) -> None:
        self._client = client

    def run(self, arguments: argparse.Namespace) -> GateOutcome:
        target = AgentTarget.parse(arguments.target, arguments.project)
        if arguments.spec:
            if target.number is not None:
                raise CliError("give project/agent with --spec, not a version")
            version = self._client.push_version(target, self.read_spec(arguments.spec))
            target.number = version["number"]
            state = "new" if version["created"] else "unchanged"
            self.log(f"{version['ref']} ({state}, {version['content_hash'][:12]})")
        elif target.number is None:
            raise CliError("give project/agent@vN, or project/agent with --spec")

        gate = self._client.start_gate(
            target, arguments.suite, self.baseline(arguments.baseline), arguments.force
        )
        if gate["reused"]:
            self.log(f"same inputs as gate run {gate['id']}: result reused")
        else:
            self.log(f"gate run {gate['id']} started (run {gate['run_id']})")
        return self._client.wait_gate(gate, arguments.timeout)

    @staticmethod
    def read_spec(path: str) -> dict:
        file = Path(path)
        if not file.is_file():
            raise CliError(f"spec file '{path}' does not exist")
        spec = yaml.safe_load(file.read_text(encoding="utf-8"))
        if not isinstance(spec, dict):
            raise CliError(f"spec file '{path}' must hold a mapping")
        return spec

    @staticmethod
    def baseline(text: str) -> str | int | None:
        if text == "none":
            return None
        return int(text) if text.isdigit() else text

    @staticmethod
    def log(message: str) -> None:
        # Progress goes to stderr so that stdout holds only the report.
        print(message, file=sys.stderr)


class Cli:
    def __init__(self, client: StudioClient | None = None) -> None:
        self._client = client

    def parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="evenbeam", description=__doc__.split("\n")[0]
        )
        commands = parser.add_subparsers(dest="command", required=True)
        gate = commands.add_parser("gate", help="run the release gate of a version")
        gate.add_argument(
            "target", help="project/agent@vN, or project/agent with --spec"
        )
        gate.add_argument("--spec", help="agent spec YAML to register first")
        gate.add_argument(
            "--project",
            help="project of the agent; then the target may be agent@vN",
        )
        gate.add_argument(
            "--suite", default="", help="suite name (default: agent type)"
        )
        gate.add_argument(
            "--baseline", default="production", help="production, a number or none"
        )
        gate.add_argument("--force", action="store_true", help="do not reuse results")
        gate.add_argument("--format", choices=["markdown", "json"], default="markdown")
        gate.add_argument("--output", help="also write the report to this file")
        gate.add_argument("--timeout", type=float, default=1800.0, help="seconds")
        return parser

    def main(self, argv: list[str] | None = None) -> int:
        arguments = self.parser().parse_args(argv)
        try:
            client = self._client or StudioClient.connect(
                os.getenv("STUDIO_URL", "http://localhost:8000"),
                os.getenv("STUDIO_API_KEY", ""),
            )
            outcome = GateCommand(client).run(arguments)
        except CliError as error:
            print(f"evenbeam: {error}", file=sys.stderr)
            return error.exit_code
        text = self.render(outcome, arguments.format)
        print(text)
        if arguments.output:
            Path(arguments.output).write_text(text + "\n", encoding="utf-8")
        GateCommand.log(f"verdict: {outcome.gate['verdict']}")
        return int(outcome.exit_code)

    @staticmethod
    def render(outcome: GateOutcome, fmt: str) -> str:
        if fmt == "json":
            body = {
                "gate": outcome.gate,
                "exit_code": int(outcome.exit_code),
                "report": outcome.report_data,
            }
            return json.dumps(body, indent=2, default=str)
        gate = outcome.gate
        header = (
            f"## Release gate: {gate['version']} — {gate['verdict']}\n\n"
            f"Suite `{gate['suite']}`, baseline `{gate['baseline'] or 'none'}`, "
            f"gate run {gate['id']}"
            + (" (reused result)" if gate.get("reused") else "")
        )
        # The CLI header replaces the report's own first heading.
        lines = outcome.report_markdown.splitlines()
        if lines and lines[0].startswith("## "):
            lines = lines[1:]
        return f"{header}\n\n" + "\n".join(lines).strip()

    @classmethod
    def entry(cls) -> None:
        sys.exit(cls().main())
