"""A version spec from the nodes of a run: "create a version with these settings"."""

from typing import Any, ClassVar

from llmops_studio.engine import Workflow, WorkflowNode

from .models import RunRecord, VersionSpecDraft


class VersionSpecDrafter:
    """Reads the model, prompt and RAG settings of a run.

    A gate run has a ``candidate_`` and a ``baseline_`` branch: the candidate
    is used. In another run the first node of each type is used.
    """

    RAG_FIXED: ClassVar[dict[str, Any]] = {"top_k": 2, "embedder": "chroma-default"}

    def draft(self, run: RunRecord) -> VersionSpecDraft:
        workflow = run.workflow
        spec: dict[str, Any] = {}
        missing: list[str] = []
        choices: dict[str, list[Any]] = {}

        model = self._node(workflow, "model_ref")
        rag = self._node(workflow, "rag_benchmark")
        if model is not None:
            spec["model"] = model.config["alias"]
            spec["params"] = {
                "temperature": model.config.get("temperature", 0.0),
                "max_tokens": model.config.get("max_tokens", 512),
            }
        elif rag is not None and rag.config.get("models"):
            spec["model"] = self._pick(rag.config["models"], "model", choices)
        else:
            missing.append("model")

        prompt = self._node(workflow, "prompt_template")
        if prompt is not None:
            spec["prompt"] = {
                key: prompt.config[key]
                for key in ("name", "version", "system", "template")
                if key in prompt.config
            }
        else:
            missing.append("prompt")

        if rag is not None:
            spec["rag"] = {
                "chunk_size": self._pick(
                    rag.config.get("chunk_sizes", [300]), "rag.chunk_size", choices
                ),
                "chunk_overlap": self._pick(
                    rag.config.get("chunk_overlaps", [30]), "rag.chunk_overlap", choices
                ),
                **self.RAG_FIXED,
            }
            if rag.config.get("corpus_sha256"):
                spec["corpus_ref"] = rag.config["corpus_sha256"]
            if rag.config.get("judge_model"):
                spec["judge"] = rag.config["judge_model"]
        return VersionSpecDraft(
            run_id=run.id, spec=spec, missing=missing, choices=choices
        )

    @staticmethod
    def _node(workflow: Workflow, node_type: str) -> WorkflowNode | None:
        nodes = [node for node in workflow.nodes if node.type == node_type]
        candidate = [node for node in nodes if node.id.startswith("candidate_")]
        return (candidate or nodes or [None])[0]

    @staticmethod
    def _pick(values: list[Any], field: str, choices: dict[str, list[Any]]) -> Any:
        if len(values) > 1:
            choices[field] = list(values)
        return values[0]
