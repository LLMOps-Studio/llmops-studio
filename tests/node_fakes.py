"""A scripted gateway client and a classification dataset for node tests."""

import json
from pathlib import Path
from typing import Any, ClassVar

from evenbeam.client.lab_directory import LabDirectory
from evenbeam.client.models import ChatMessage, ChatReply, LabStatus
from evenbeam.engine import Workflow, WorkflowEdge, WorkflowNode
from evenbeam.providers import (
    ModelStatus,
    OllamaReport,
    OllamaServer,
    ProviderReport,
    ProviderStatus,
    UpstreamModels,
)


class FakeChatClient:
    """Answers like a model that labels support tickets.

    - "good": always the right label, as JSON
    - "bad": the wrong label for every item whose index is a multiple of 3
    - "down": every call fails
    """

    LABELS = ("refund", "no_refund")

    def __init__(self, truth: dict[str, str]) -> None:
        self.truth = truth  # ticket text -> label
        self.calls = 0

    async def chat(
        self,
        model: str,
        messages: list[ChatMessage],
        temperature: float,
        max_tokens: int,
    ) -> ChatReply:
        self.calls += 1
        if model == "down":
            raise ConnectionError("model is down")
        text = messages[-1].content.removeprefix("Ticket: ")
        label = self.truth[text]
        if model == "bad" and int(text.split("#")[1]) % 3 == 0:
            label = next(other for other in self.LABELS if other != label)
        return ChatReply(
            output=json.dumps({"label": label}),
            latency_s=0.2,
            prompt_tokens=20,
            completion_tokens=8,
        )


class TicketDataset:
    SIZE = 40

    @classmethod
    def write(cls, folder: Path) -> dict[str, str]:
        """Write tickets.jsonl into ``folder``; return text -> label."""
        records = [
            {
                "id": f"t{index}",
                "text": f"ticket #{index}",
                "label": "refund" if index % 2 else "no_refund",
            }
            for index in range(cls.SIZE)
        ]
        lines = "\n".join(json.dumps(record) for record in records)
        (folder / "tickets.jsonl").write_text(lines + "\n", encoding="utf-8")
        return {record["text"]: record["label"] for record in records}


class GateWorkflow:
    """dataset -> generate(model) -> checks -> gate -> report."""

    SCHEMA: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {"label": {"enum": ["refund", "no_refund"]}},
        "required": ["label"],
    }

    @classmethod
    def build(cls, candidate: str, baseline: str | None = None) -> Workflow:
        nodes = [
            WorkflowNode(
                id="data",
                type="dataset_loader",
                config={"path": "tickets.jsonl", "expected_field": "label"},
            ),
            WorkflowNode(
                id="prompt",
                type="prompt_template",
                config={"name": "classify", "template": "Ticket: {text}"},
            ),
            *cls._model_branch("cand", candidate),
            WorkflowNode(
                id="schema", type="schema_check", config={"json_schema": cls.SCHEMA}
            ),
            WorkflowNode(id="determinism", type="determinism_check"),
            WorkflowNode(id="latency", type="latency_profile"),
            WorkflowNode(
                id="gate",
                type="gate",
                config={
                    "rates": {"schema_valid": 0.85, "match": 0.8, "determinism": 0.85},
                    "p95_max_s": 1.0,
                },
            ),
            WorkflowNode(id="report", type="report"),
        ]
        edges = [
            *cls._branch_edges("cand"),
            cls.edge("cand_gen.predictions", "schema.predictions"),
            cls.edge("cand_gen.predictions", "determinism.predictions"),
            cls.edge("cand_gen.predictions", "latency.predictions"),
            cls.edge("schema.schema_valid", "gate.rates"),
            cls.edge("cand_match.rate", "gate.rates"),
            cls.edge("determinism.rate", "gate.rates"),
            cls.edge("latency.latency", "gate.latency"),
            cls.edge("gate.verdict", "report.verdict"),
            cls.edge("cand_match.rate", "report.rates"),
            cls.edge("latency.latency", "report.latency"),
        ]
        if baseline is not None:
            nodes += [
                *cls._model_branch("base", baseline),
                WorkflowNode(id="compare", type="compare_paired"),
            ]
            edges += [
                *cls._branch_edges("base"),
                cls.edge("base_match.scores", "compare.baseline"),
                cls.edge("cand_match.scores", "compare.candidate"),
                cls.edge("compare.comparison", "gate.comparison"),
            ]
        return Workflow(name="ticket-gate", nodes=nodes, edges=edges)

    @staticmethod
    def _model_branch(prefix: str, model: str) -> list[WorkflowNode]:
        return [
            WorkflowNode(
                id=f"{prefix}_model", type="model_ref", config={"alias": model}
            ),
            WorkflowNode(id=f"{prefix}_gen", type="generate", config={"reruns": 2}),
            WorkflowNode(
                id=f"{prefix}_match",
                type="match_scorer",
                config={"scorer": {"name": "json_field", "field": "label"}},
            ),
        ]

    @classmethod
    def _branch_edges(cls, prefix: str) -> list[WorkflowEdge]:
        return [
            cls.edge("data.dataset", f"{prefix}_gen.dataset"),
            cls.edge(f"{prefix}_model.model", f"{prefix}_gen.model"),
            cls.edge("prompt.prompt", f"{prefix}_gen.prompt"),
            cls.edge(f"{prefix}_gen.predictions", f"{prefix}_match.predictions"),
        ]

    @staticmethod
    def edge(source: str, target: str) -> WorkflowEdge:
        source_node, source_port = source.split(".")
        target_node, target_port = target.split(".")
        return WorkflowEdge(
            source=source_node,
            source_port=source_port,
            target=target_node,
            target_port=target_port,
        )


class FakeModelDirectory:
    """The model lists of a gateway: providers and Ollama tags with digests.

    "good" and "bad" are Ollama models; "fast" is an alias of "good".
    Change ``digests`` to act like ``ollama pull``.
    """

    def __init__(self) -> None:
        self.digests = {"good": "sha256:aaa", "bad": "sha256:bbb"}

    async def model_providers(self) -> dict[str, str]:
        return {"good": "ollama", "bad": "ollama", "fast": "ollama"}

    async def tags(self) -> list[dict]:
        models = [
            {"name": name, "model": name, "digest": digest}
            for name, digest in self.digests.items()
        ]
        return [
            *models,
            {"name": "fast", "model": "good", "details": {"provider": "ollama"}},
        ]


class FakeLabDirectory:
    """Labs of a deployment without DNS: ``installed`` names the labs."""

    def __init__(self, installed: set[str] | None = None) -> None:
        self.installed_labs = (
            installed
            if installed is not None
            else {"prompt", "schema", "review", "memory", "rag"}
        )

    async def missing(self, labs: set[str]) -> list[str]:
        return sorted(labs - self.installed_labs)

    async def turned_off(self, labs: set[str]) -> list[str]:
        return []

    async def statuses(self) -> list[LabStatus]:
        return [
            LabStatus(
                name=lab,
                profile=LabDirectory.PROFILES[lab],
                installed=lab in self.installed_labs,
                healthy=lab in self.installed_labs,
            )
            for lab in sorted(LabDirectory.PROFILES)
        ]


class FakeGatewayAdmin:
    """The admin API of a gateway with Ollama (local) and Groq (remote)."""

    def __init__(self) -> None:
        self.mode = "allowlist"
        self.allowlist = ["api.groq.com"]
        self.keys: dict[str, str] = {}
        self.added: dict[str, str] = {}
        self.models: dict[str, tuple[str, str]] = {}
        self.ollama_url = "http://ollama:11434"

    async def providers(self) -> ProviderReport:
        return ProviderReport(
            egress_mode=self.mode,
            allowlist=list(self.allowlist),
            providers=[
                ProviderStatus(
                    name="groq",
                    kind="openai_compat",
                    local=False,
                    host="api.groq.com",
                    key_env="GROQ_API_KEY",
                    key_set=True,
                    key_source="app" if "groq" in self.keys else "env",
                    allowed="api.groq.com" in self.allowlist,
                ),
                ProviderStatus(
                    name="ollama",
                    kind="ollama",
                    local=True,
                    host="ollama",
                    key_env="",
                    key_set=False,
                    key_source="none",
                    allowed=True,
                ),
                *(
                    ProviderStatus(
                        name=name,
                        kind="openai_compat",
                        local=False,
                        host=url,
                        key_env="",
                        key_set=name in self.keys,
                        allowed=False,
                        added=True,
                    )
                    for name, url in self.added.items()
                ),
            ],
            models=[
                ModelStatus(name=name, provider=provider, model=model, added=True)
                for name, (provider, model) in self.models.items()
            ],
        )

    async def set_egress(
        self, mode: str | None, hosts: list[str] | None
    ) -> ProviderReport:
        self.mode = mode or self.mode
        if hosts is not None:
            self.allowlist = sorted(set(hosts))
        return await self.providers()

    async def set_key(self, provider: str, key: str | None) -> ProviderReport:
        if key is None:
            self.keys.pop(provider, None)
        else:
            self.keys[provider] = key
        return await self.providers()

    async def add_provider(self, name: str, base_url: str) -> ProviderReport:
        self.added[name] = base_url
        return await self.providers()

    async def remove_provider(self, name: str) -> ProviderReport:
        self.added.pop(name)
        return await self.providers()

    async def upstream_models(self, provider: str) -> UpstreamModels:
        return UpstreamModels(provider=provider, models=["a", "b"])

    async def add_model(self, name: str, provider: str, model: str) -> ProviderReport:
        self.models[name] = (provider, model)
        return await self.providers()

    async def remove_model(self, name: str) -> ProviderReport:
        self.models.pop(name)
        return await self.providers()

    async def ollama(self) -> OllamaReport:
        return OllamaReport(
            url=self.ollama_url,
            connected=True,
            changed=self.ollama_url != "http://ollama:11434",
            found=[
                OllamaServer(url=self.ollama_url, models=["good"], this_computer=True)
            ],
        )

    async def set_ollama(self, url: str | None) -> OllamaReport:
        self.ollama_url = url or "http://ollama:11434"
        return await self.ollama()

    async def close(self) -> None:
        return None
