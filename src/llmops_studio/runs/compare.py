"""Puts the settings and the results of two runs side by side."""

from typing import Any

from llmops_studio.engine import WorkflowNode

from .models import MetricPair, MetricValue, RunComparison, RunRecord, SettingDiff


class RunComparer:
    """Nodes match by id. For each node, the config fields that differ and
    the numbers of its outputs: rates with their interval and n, latency
    p50/p95 with n (and TTFT, tokens/s when known), the verdict of a gate and the top-level numbers of a lab
    answer."""

    def compare(self, a: RunRecord, b: RunRecord) -> RunComparison:
        nodes_a = {node.id: node for node in a.workflow.nodes}
        nodes_b = {node.id: node for node in b.workflow.nodes}
        shared = [node_id for node_id in nodes_a if node_id in nodes_b]
        settings = [
            diff
            for node_id in shared
            for diff in self.settings(node_id, nodes_a[node_id], nodes_b[node_id])
        ]
        metrics_a = self.metrics(a)
        metrics_b = self.metrics(b)
        keys = list(metrics_a) + [key for key in metrics_b if key not in metrics_a]
        return RunComparison(
            a=a,
            b=b,
            duration_s=(self.duration(a), self.duration(b)),
            settings=settings,
            only_a=[node_id for node_id in nodes_a if node_id not in nodes_b],
            only_b=[node_id for node_id in nodes_b if node_id not in nodes_a],
            metrics=[
                MetricPair(
                    node_id=node_id,
                    metric=metric,
                    a=metrics_a.get((node_id, metric)),
                    b=metrics_b.get((node_id, metric)),
                )
                for node_id, metric in keys
            ],
        )

    @staticmethod
    def settings(node_id: str, a: WorkflowNode, b: WorkflowNode) -> list[SettingDiff]:
        diffs = []
        if a.type != b.type:
            diffs.append(SettingDiff(node_id=node_id, field="type", a=a.type, b=b.type))
        for field in list(a.config) + [key for key in b.config if key not in a.config]:
            if a.config.get(field) != b.config.get(field):
                diffs.append(
                    SettingDiff(
                        node_id=node_id,
                        field=field,
                        a=a.config.get(field),
                        b=b.config.get(field),
                    )
                )
        return diffs

    def metrics(self, run: RunRecord) -> dict[tuple[str, str], MetricValue]:
        found: dict[tuple[str, str], MetricValue] = {}
        for node in run.nodes:
            for port, value in (node.outputs or {}).items():
                for name, metric in self.port_metrics(port, value):
                    found[(node.node_id, name)] = metric
        return found

    def port_metrics(self, port: str, value: Any) -> list[tuple[str, MetricValue]]:
        if not isinstance(value, dict):
            return []
        if {"proportion", "lower", "upper", "n"} <= value.keys():
            label = f"{port} · {value['name']}" if value.get("name") else port
            metric = MetricValue(
                value=value["proportion"],
                lower=value["lower"],
                upper=value["upper"],
                n=value["n"],
            )
            return [(label, metric)]
        if {"p50", "p95", "n"} <= value.keys():
            pairs = [
                (f"{port} p50 s", MetricValue(value=value["p50"], n=value["n"])),
                (f"{port} p95 s", MetricValue(value=value["p95"], n=value["n"])),
            ]
            if value.get("ttft_p50") is not None:
                n = value.get("ttft_n")
                pairs += [
                    (f"{port} TTFT p50 s", MetricValue(value=value["ttft_p50"], n=n)),
                    (f"{port} TTFT p95 s", MetricValue(value=value["ttft_p95"], n=n)),
                ]
            if value.get("tokens_per_s") is not None:
                pairs.append(
                    (f"{port} tokens/s", MetricValue(value=value["tokens_per_s"]))
                )
            return pairs
        if "verdict" in value:
            return [(port, MetricValue(text=str(value["verdict"])))]
        if {"lab", "endpoint", "data"} <= value.keys():
            return [
                (name, MetricValue(value=number))
                for name, number in value["data"].items()
                if self.is_number(number)
            ]
        return []

    @staticmethod
    def is_number(value: Any) -> bool:
        return isinstance(value, int | float) and not isinstance(value, bool)

    @staticmethod
    def duration(run: RunRecord) -> float | None:
        if run.finished_at is None:
            return None
        return round((run.finished_at - run.created_at).total_seconds(), 3)
