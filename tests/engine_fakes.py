"""Small nodes and an observer for the engine tests."""

import asyncio
from typing import Any

from pydantic import Field

from llmops_studio.engine import (
    Node,
    NodeCatalog,
    NodeConfig,
    NodeSpec,
    Port,
    PortType,
    RunContext,
    RunEvent,
    RunObserver,
)


class SourceConfig(NodeConfig):
    rows: list[str] = Field(default_factory=lambda: ["a", "b"])
    delay_s: float = 0.0


class SourceNode(Node):
    spec = NodeSpec(
        type="source",
        title="Source",
        category="data",
        outputs=[Port(name="dataset", type=PortType.DATASET)],
    )
    config_model = SourceConfig

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        await asyncio.sleep(self.config.delay_s)
        return {"dataset": list(self.config.rows)}


class UpperNode(Node):
    """Dataset in, predictions out."""

    spec = NodeSpec(
        type="upper",
        title="Upper",
        category="model",
        inputs=[Port(name="dataset", type=PortType.DATASET)],
        outputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {"predictions": [row.upper() for row in inputs["dataset"]]}


class CountNode(Node):
    spec = NodeSpec(
        type="count",
        title="Count",
        category="score",
        inputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
        outputs=[Port(name="scores", type=PortType.SCORES)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {"scores": {"n": len(inputs["predictions"])}}


class BrokenNode(Node):
    spec = NodeSpec(
        type="broken",
        title="Broken",
        category="model",
        inputs=[Port(name="dataset", type=PortType.DATASET)],
        outputs=[Port(name="predictions", type=PortType.PREDICTIONS)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        raise RuntimeError("model is down")


class FlakyNode(Node):
    """Fails the first attempt, then succeeds."""

    spec = NodeSpec(
        type="flaky",
        title="Flaky",
        category="data",
        outputs=[Port(name="dataset", type=PortType.DATASET)],
        retries=2,
    )
    calls = 0

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        FlakyNode.calls += 1
        if FlakyNode.calls == 1:
            raise ConnectionError("first call fails")
        return {"dataset": ["x"]}


class SlowNode(Node):
    spec = NodeSpec(
        type="slow",
        title="Slow",
        category="data",
        outputs=[Port(name="dataset", type=PortType.DATASET)],
        timeout_s=0.05,
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {"dataset": []}


class WrongOutputNode(Node):
    spec = NodeSpec(
        type="wrong_output",
        title="Wrong output",
        category="data",
        outputs=[Port(name="dataset", type=PortType.DATASET)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {"rows": []}


class OptionalInputNode(Node):
    spec = NodeSpec(
        type="optional_input",
        title="Optional input",
        category="report",
        inputs=[Port(name="scores", type=PortType.SCORES, required=False)],
        outputs=[Port(name="report", type=PortType.REPORT)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {"report": "scores" in inputs}


class CollectNode(Node):
    """Takes any number of score edges."""

    spec = NodeSpec(
        type="collect",
        title="Collect",
        category="report",
        inputs=[Port(name="scores", type=PortType.SCORES, multiple=True)],
        outputs=[Port(name="report", type=PortType.REPORT)],
    )

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        return {"report": [score["n"] for score in inputs["scores"]]}


class RecordingObserver(RunObserver):
    def __init__(self) -> None:
        self.events: list[RunEvent] = []

    async def on_event(self, event: RunEvent) -> None:
        self.events.append(event)


class FakeCatalog:
    NODES = (
        SourceNode,
        UpperNode,
        CountNode,
        BrokenNode,
        FlakyNode,
        SlowNode,
        WrongOutputNode,
        OptionalInputNode,
        CollectNode,
    )

    @classmethod
    def build(cls) -> NodeCatalog:
        catalog = NodeCatalog()
        for node_class in cls.NODES:
            catalog.register(node_class)
        return catalog
