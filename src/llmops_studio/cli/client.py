"""A small synchronous client of the studio-core API for the CLI."""

import time
from typing import Any

import httpx

from .errors import CliError
from .models import AgentTarget, GateOutcome


class StudioClient:
    def __init__(self, http: httpx.Client, poll_s: float = 2.0) -> None:
        self._http = http
        self._poll_s = poll_s

    @classmethod
    def connect(cls, url: str, api_key: str, timeout_s: float = 30.0) -> "StudioClient":
        if not api_key:
            raise CliError("set STUDIO_API_KEY (create one under /api/v1/me/api-keys)")
        http = httpx.Client(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )
        return cls(http)

    def push_version(self, target: AgentTarget, spec: dict[str, Any]) -> dict:
        """Register a version; the same spec returns the existing version."""
        return self._call(
            "POST", f"{target.path}/versions", params=target.params, json=spec
        )

    def start_gate(
        self, target: AgentTarget, suite: str, baseline: str | int | None, force: bool
    ) -> dict:
        body = {"suite": suite, "baseline": baseline, "force": force}
        path = f"{target.path}/versions/{target.number}/gates"
        return self._call("POST", path, params=target.params, json=body)

    def wait_gate(self, gate: dict, timeout_s: float) -> GateOutcome:
        deadline = time.monotonic() + timeout_s
        while gate["verdict"] is None:
            if time.monotonic() > deadline:
                raise CliError(
                    f"gate run {gate['id']} did not end in {timeout_s:.0f} s"
                )
            time.sleep(self._poll_s)
            gate = self._call("GET", f"/api/v1/gates/{gate['id']}")
        report = self._report(gate["run_id"]) if gate["run_id"] else {}
        return GateOutcome(
            gate=gate,
            report_markdown=report.get("markdown", ""),
            report_data=report.get("data", {}),
        )

    def _report(self, run_id: str) -> dict:
        run = self._call("GET", f"/api/v1/runs/{run_id}")
        for node in run["nodes"]:
            if node["node_type"] == "report" and node["outputs"]:
                return node["outputs"]["report"]
        return {"markdown": f"The run ended without a report: {run.get('error')}"}

    def _call(self, method: str, path: str, **kwargs: Any) -> dict:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise CliError(f"cannot reach studio-core: {error}") from error
        if response.is_success:
            return response.json()
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = response.text[:300]
        raise CliError(f"{method} {path}: {response.status_code} {message}")
