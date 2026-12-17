"""Counts the tokens of the model calls of a run, per model."""

from typing import Any, Protocol

from llmops_studio.auth import Principal

from .models import ModelUsage, NodeRunRecord, RunUsage


class UsagePricing(Protocol):
    """Gives the provider and the cost of each model (providers package)."""

    async def price(self, usage: RunUsage) -> RunUsage: ...


class ProviderGuard(Protocol):
    """Refuses models whose provider the project may not use (providers
    package)."""

    async def check(
        self, principal: Principal, project_id: int, models: set[str]
    ) -> None: ...


class QuotaGuard(Protocol):
    """Refuses new work of a project that used its daily limit (quotas
    package)."""

    async def check(self, principal: Principal | None, project_id: int) -> None: ...

    async def add(self, project_id: int, requests: int, tokens: int = 0) -> None: ...


class UsageMeter:
    """Reads the node outputs that carry tokens.

    - ``predictions`` of generate: one row per call, with its tokens.
    - ``result`` of the RAG lab: each row has the judge model and the
      tokens of its calls.
    """

    def count(self, nodes: list[NodeRunRecord]) -> RunUsage | None:
        totals: dict[str, ModelUsage] = {}
        for node in nodes:
            for output in (node.outputs or {}).values():
                if isinstance(output, dict):
                    self._predictions(output, totals)
                    self._judge(output, totals)
        if not totals:
            return None
        models = sorted(totals.values(), key=lambda usage: usage.model)
        return RunUsage(
            models=models,
            prompt_tokens=sum(usage.prompt_tokens for usage in models),
            completion_tokens=sum(usage.completion_tokens for usage in models),
        )

    def _predictions(
        self, output: dict[str, Any], totals: dict[str, ModelUsage]
    ) -> None:
        model = output.get("model")
        rows = output.get("rows")
        if not isinstance(model, str) or not isinstance(rows, list):
            return
        for row in rows:
            if isinstance(row, dict) and (
                row.get("prompt_tokens") is not None
                or row.get("completion_tokens") is not None
            ):
                self._add(
                    totals,
                    model,
                    1,
                    row.get("prompt_tokens") or 0,
                    row.get("completion_tokens") or 0,
                )

    def _judge(self, output: dict[str, Any], totals: dict[str, ModelUsage]) -> None:
        data = output.get("data")
        if output.get("lab") != "rag" or not isinstance(data, dict):
            return
        for row in data.get("results") or []:
            if (
                isinstance(row, dict)
                and row.get("judge_model")
                and row.get("judge_calls")
            ):
                self._add(
                    totals,
                    row["judge_model"],
                    row["judge_calls"],
                    row.get("judge_prompt_tokens") or 0,
                    row.get("judge_completion_tokens") or 0,
                )

    @staticmethod
    def _add(
        totals: dict[str, ModelUsage],
        model: str,
        calls: int,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> None:
        usage = totals.setdefault(
            model,
            ModelUsage(model=model, calls=0, prompt_tokens=0, completion_tokens=0),
        )
        usage.calls += int(calls)
        usage.prompt_tokens += int(prompt_tokens)
        usage.completion_tokens += int(completion_tokens)
