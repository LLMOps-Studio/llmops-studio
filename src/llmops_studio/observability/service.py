"""Reads the gateway's /metrics and builds the observability report."""

import math
from collections import defaultdict

from prometheus_client.parser import text_string_to_metric_families

from llmops_studio.client.gateway import GatewayChatClient
from llmops_studio.runs import RunStore
from llmops_studio.system import RunCounts

from .histogram import Histogram
from .models import GatewayTotals, LatencyRow, ObservabilityReport, Rejection


class ObservabilityService:
    """Latency is shown as percentiles with n; means are not shown."""

    def __init__(self, gateway: GatewayChatClient, store: RunStore) -> None:
        self._gateway = gateway
        self._store = store

    async def report(self) -> ObservabilityReport:
        waiting, running = await self._store.counts()
        runs = RunCounts(waiting=waiting, running=running)
        text = await self._gateway.metrics()
        if text is None:
            return ObservabilityReport(
                reachable=False, totals=None, rows=[], rejections=[], runs=runs
            )
        return self.parse(text, runs)

    @classmethod
    def parse(cls, text: str, runs: RunCounts) -> ObservabilityReport:
        latency: dict[tuple[str, str], Histogram] = defaultdict(Histogram)
        ttft: dict[tuple[str, str], Histogram] = defaultdict(Histogram)
        overhead, queue_wait = Histogram(), Histogram()
        tokens: dict[tuple[str, str], float] = defaultdict(float)
        rejected: dict[tuple[str, str], float] = defaultdict(float)

        for family in text_string_to_metric_families(text):
            for sample in family.samples:
                labels = sample.labels
                if sample.name.endswith("_bucket"):
                    bound = math.inf if labels["le"] == "+Inf" else float(labels["le"])
                    pair = (labels.get("key", ""), labels.get("model", ""))
                    if family.name == "llm_request_seconds":
                        latency[pair].add(bound, sample.value)
                    elif family.name == "llm_ttft_seconds":
                        ttft[pair].add(bound, sample.value)
                    elif family.name == "gateway_overhead_seconds":
                        overhead.add(bound, sample.value)
                    elif family.name == "gateway_queue_wait_seconds":
                        queue_wait.add(bound, sample.value)
                elif sample.name == "llm_tokens_total":
                    tokens[(labels["key"], labels["model"])] += sample.value
                elif sample.name == "gateway_rejected_total":
                    rejected[(labels["key"], labels["reason"])] += sample.value

        rows = [
            LatencyRow(
                key=key,
                model=model,
                n=histogram.count,
                p50_s=histogram.quantile(0.50),
                p95_s=histogram.quantile(0.95),
                p99_s=histogram.quantile(0.99),
                ttft_p95_s=(
                    ttft[(key, model)].quantile(0.95) if (key, model) in ttft else None
                ),
                tokens=int(tokens.get((key, model), 0)),
            )
            for (key, model), histogram in sorted(latency.items())
            if histogram.count > 0
        ]
        everything = Histogram().merge(latency.values())
        rejections = [
            Rejection(key=key, reason=reason, count=int(count))
            for (key, reason), count in sorted(rejected.items())
            if count > 0
        ]
        return ObservabilityReport(
            reachable=True,
            totals=GatewayTotals(
                n=everything.count,
                p50_s=everything.quantile(0.50),
                p95_s=everything.quantile(0.95),
                overhead_p95_s=overhead.quantile(0.95),
                queue_wait_p95_s=queue_wait.quantile(0.95),
                rejected=sum(item.count for item in rejections),
            ),
            rows=rows,
            rejections=rejections,
            runs=runs,
        )
