"""Loads suites from YAML and compiles a suite into a workflow."""

import hashlib
import json
from pathlib import Path

import yaml

from evenbeam.agents import VersionSpec
from evenbeam.engine import Workflow, WorkflowEdge, WorkflowNode
from evenbeam.errors import NotFoundError

from .models import GateSettings, Suite


class SuiteStore:
    """Suites are files: ``<suites_dir>/<name>.yaml``, reviewed in git."""

    def __init__(self, suites_dir: str, datasets_dir: str) -> None:
        self._suites = Path(suites_dir)
        self._datasets = Path(datasets_dir)

    def load(self, name: str) -> Suite:
        if not name.replace("-", "").replace("_", "").isalnum():
            raise NotFoundError(f"suite '{name}' does not exist")
        path = self._suites / f"{name}.yaml"
        if not path.is_file():
            raise NotFoundError(f"suite '{name}' does not exist")
        return Suite.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))

    def names(self) -> list[str]:
        if not self._suites.is_dir():
            return []
        return sorted(path.stem for path in self._suites.glob("*.yaml"))

    @staticmethod
    def resolve(suite: Suite, settings: GateSettings, sha256: str | None) -> Suite:
        """The suite with an agent's settings: its dataset and thresholds."""
        data = suite.model_dump(mode="json")
        if sha256 is not None:
            data["dataset"]["sha256"] = sha256
        for name, value in settings.rates.items():
            data["checks"][name] = {"min_ci_lower": value}
        if settings.p95_max_s is not None:
            data["checks"]["latency"] = {"p95_max_s": settings.p95_max_s}
        for name in Suite.OPTIONAL:
            added = getattr(settings, name)
            if added is not None:
                data[name] = added.model_dump(mode="json")
        if settings.margin is not None and data["checks"].get("vs_baseline"):
            data["checks"]["vs_baseline"]["margin"] = settings.margin
        return Suite.model_validate(data)

    @staticmethod
    def required_fields(suite: Suite) -> list[str]:
        fields = list(suite.dataset.fields)
        if suite.dataset.expected_field:
            fields.append(suite.dataset.expected_field)
        return fields

    def dataset_file(self, suite: Suite) -> tuple[bytes, str] | None:
        """The bytes and the file name of the suite's own dataset in git;
        None when the file is missing."""
        root = self._datasets.resolve()
        dataset = (root / suite.dataset.path).resolve()
        if dataset.is_relative_to(root) and dataset.is_file():
            return dataset.read_bytes(), dataset.name
        return None

    def dataset_sha256(self, suite: Suite) -> str | None:
        """sha256 of the dataset of a suite: the uploaded version, or the
        bytes of the file in git. None when the file is missing."""
        if suite.dataset.sha256 is not None:
            return suite.dataset.sha256
        root = self._datasets.resolve()
        dataset = (root / suite.dataset.path).resolve()
        if dataset.is_relative_to(root) and dataset.is_file():
            return hashlib.sha256(dataset.read_bytes()).hexdigest()
        return None

    def suite_hash(self, suite: Suite) -> str:
        """Hash of the suite and of its dataset: a change of either makes
        earlier gate results stale. An uploaded dataset is named by its
        sha256; a suite file by its bytes."""
        digest = hashlib.sha256()
        data = suite.model_dump(mode="json")
        if data["dataset"].get("sha256") is None:
            # Hashes of suites without uploads stay as they were.
            data["dataset"].pop("sha256", None)
        for name in Suite.OPTIONAL:
            if data[name] is None:
                del data[name]
        digest.update(json.dumps(data, sort_keys=True).encode())
        if suite.dataset.sha256 is not None:
            digest.update(suite.dataset.sha256.encode())
            return digest.hexdigest()
        root = self._datasets.resolve()
        dataset = (root / suite.dataset.path).resolve()
        if dataset.is_relative_to(root) and dataset.is_file():
            digest.update(dataset.read_bytes())
        return digest.hexdigest()


class SuiteCompiler:
    """Builds the gate workflow of one suite, candidate and optional baseline.

    One compiler per workflow. The result is an ordinary workflow: the
    canvas can open it, and the run is stored like any other.
    """

    def __init__(self, suite: Suite) -> None:
        self._suite = suite
        self._nodes: list[WorkflowNode] = []
        self._edges: list[WorkflowEdge] = []

    def compile(
        self,
        candidate_ref: str,
        candidate: VersionSpec,
        baseline: VersionSpec | None = None,
    ) -> Workflow:
        suite = self._suite
        checks = suite.checks
        thresholds: dict[str, float] = {}

        self._node(
            "dataset",
            "dataset_loader",
            {
                "path": suite.dataset.path,
                "sha256": suite.dataset.sha256,
                "expected_field": suite.dataset.expected_field,
                "fields": suite.dataset.fields,
            },
        )
        self._branch("candidate", candidate)

        if suite.json_schema is not None:
            self._node("schema", "schema_check", {"json_schema": suite.json_schema})
            self._edge("candidate_generate.predictions", "schema.predictions")
            for name in ("json_valid", "schema_valid", "enum_valid"):
                threshold = getattr(checks, name)
                if threshold is not None:
                    thresholds[name] = threshold.min_ci_lower
                    self._edge(f"schema.{name}", "gate.rates")
        if suite.review:
            for name in ("security_recall", "finding_precision"):
                threshold = getattr(checks, name)
                if threshold is not None:
                    thresholds[name] = threshold.min_ci_lower
                    self._edge(f"candidate_findings.{name}", "gate.rates")
                    self._edge(f"candidate_findings.{name}", "report.rates")
        if checks.match is not None:
            thresholds["match"] = checks.match.min_ci_lower
            self._edge("candidate_match.rate", "gate.rates")
            self._edge("candidate_match.rate", "report.rates")
        if checks.determinism is not None:
            thresholds["determinism"] = checks.determinism.min_ci_lower
            self._node("determinism", "determinism_check", {})
            self._edge("candidate_generate.predictions", "determinism.predictions")
            self._edge("determinism.rate", "gate.rates")
        if checks.latency is not None:
            self._node("latency", "latency_profile", {})
            self._edge("candidate_generate.predictions", "latency.predictions")
            self._edge("latency.latency", "gate.latency")
            self._edge("latency.latency", "report.latency")
        for name, node_type, config in self._judging():
            thresholds[name] = suite.rate_limits()[name]
            self._node(f"candidate_{name}", node_type, config)
            self._edge("dataset.dataset", f"candidate_{name}.dataset")
            self._edge(
                "candidate_generate.predictions", f"candidate_{name}.predictions"
            )
            self._edge(f"candidate_{name}.rate", "gate.rates")
            self._edge(f"candidate_{name}.rate", "report.rates")
        if checks.vs_baseline is not None and baseline is not None:
            self._branch("baseline", baseline)
            self._node(
                "compare",
                "compare_paired",
                {
                    "alpha": checks.vs_baseline.alpha,
                    "margin": checks.vs_baseline.margin,
                    "min_n": suite.min_n.paired,
                },
            )
            self._edge("baseline_match.scores", "compare.baseline")
            self._edge("candidate_match.scores", "compare.candidate")
            self._edge("compare.comparison", "gate.comparison")

        self._node(
            "gate",
            "gate",
            {
                "rates": thresholds,
                "p95_max_s": checks.latency.p95_max_s if checks.latency else None,
                "min_n_rate": suite.min_n.rate,
                "min_n_latency": suite.min_n.latency,
            },
        )
        self._node("report", "report", {})
        self._edge("gate.verdict", "report.verdict")
        return Workflow(
            name=f"gate {candidate_ref} {suite.ref}",
            nodes=self._nodes,
            edges=self._edges,
        )

    def _judging(self) -> list[tuple[str, str, dict]]:
        """The checks that ask somebody else: (rate, node type, config)."""
        suite, found = self._suite, []
        if suite.judge is not None:
            config = {
                "judge_model": suite.judge.model,
                "question": suite.judge.question,
                "concurrency": min(suite.concurrency, 16),
            }
            found.append(("judge", "model_judge", config))
        if suite.service is not None:
            config = {
                "service": suite.service.name,
                "concurrency": min(suite.concurrency, 16),
            }
            found.append(("service", "service_check", config))
        return found

    def _branch(self, prefix: str, spec: VersionSpec) -> None:
        suite = self._suite
        params = spec.params
        self._node(
            f"{prefix}_model",
            "model_ref",
            {
                "alias": spec.model,
                "temperature": params.get("temperature", 0.0),
                "max_tokens": params.get("max_tokens", 512),
            },
        )
        self._node(
            f"{prefix}_prompt",
            "prompt_template",
            spec.prompt.model_dump(),
        )
        # A review suite reviews each item with the review lab; its node keeps
        # the id of the generate step, so the latency check reads it alike.
        self._node(
            f"{prefix}_generate",
            "code_review_set" if suite.review else "generate",
            (
                {"concurrency": suite.concurrency}
                if suite.review
                else {"reruns": suite.reruns, "concurrency": suite.concurrency}
            ),
        )
        self._edge("dataset.dataset", f"{prefix}_generate.dataset")
        self._edge(f"{prefix}_model.model", f"{prefix}_generate.model")
        self._edge(f"{prefix}_prompt.prompt", f"{prefix}_generate.prompt")
        if suite.review:
            self._node(f"{prefix}_findings", "findings_scorer", {})
            self._edge(
                f"{prefix}_generate.predictions", f"{prefix}_findings.predictions"
            )
        if suite.scorer is not None:
            self._node(
                f"{prefix}_match",
                "match_scorer",
                {"name": "match", "scorer": suite.scorer.model_dump()},
            )
            self._edge(f"{prefix}_generate.predictions", f"{prefix}_match.predictions")

    def _node(self, node_id: str, node_type: str, config: dict) -> None:
        self._nodes.append(WorkflowNode(id=node_id, type=node_type, config=config))

    def _edge(self, source: str, target: str) -> None:
        source_node, source_port = source.split(".")
        target_node, target_port = target.split(".")
        self._edges.append(
            WorkflowEdge(
                source=source_node,
                source_port=source_port,
                target=target_node,
                target_port=target_port,
            )
        )
