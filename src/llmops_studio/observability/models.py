"""Models of the observability report."""

from pydantic import BaseModel

from llmops_studio.system import RunCounts


class LatencyRow(BaseModel):
    # The key label of the gateway (team/agent or a service) and the model.
    key: str
    model: str
    n: int
    p50_s: float | None
    p95_s: float | None
    p99_s: float | None
    ttft_p95_s: float | None
    tokens: int


class Rejection(BaseModel):
    key: str
    reason: str
    count: int


class GatewayTotals(BaseModel):
    n: int
    p50_s: float | None
    p95_s: float | None
    overhead_p95_s: float | None
    queue_wait_p95_s: float | None
    rejected: int


class ObservabilityReport(BaseModel):
    reachable: bool
    # Counters and histograms start with the gateway process.
    window: str = "since the gateway started"
    totals: GatewayTotals | None
    rows: list[LatencyRow]
    rejections: list[Rejection]
    runs: RunCounts
