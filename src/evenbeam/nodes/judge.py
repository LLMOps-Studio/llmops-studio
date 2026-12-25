"""Check nodes that ask a judge: a second model, or your own service."""

import asyncio
from abc import abstractmethod
from typing import Any, ClassVar

from pydantic import Field

from evenbeam.engine import Node, NodeConfig, NodeSpec, Port, PortType, RunContext
from evenbeam.judging import Judge, JudgedAnswer, ModelJudge

from .payloads import Dataset, Prediction, Predictions, Scores
from .rates import RateBuilder


class JudgingNode(Node):
    """Asks a judge about the first answer to each item.

    An item without an answer does not pass. A judge without a clear verdict
    stops the node, so the gate ends with ERROR and not with a result that
    nobody gave.
    """

    PORTS_IN: ClassVar[list[Port]] = [
        Port(name="predictions", type=PortType.PREDICTIONS),
        Port(name="dataset", type=PortType.DATASET),
    ]
    PORTS_OUT: ClassVar[list[Port]] = [
        Port(name="rate", type=PortType.RATE),
        Port(name="scores", type=PortType.SCORES),
        Port(name="judgements", type=PortType.PREDICTIONS),
    ]
    METRIC: ClassVar[str]

    @abstractmethod
    async def judge(self, context: RunContext) -> Judge: ...

    async def run(self, inputs: dict[str, Any], context: RunContext) -> dict[str, Any]:
        predictions: Predictions = inputs["predictions"]
        dataset: Dataset = inputs["dataset"]
        fields = {item.id: item.fields for item in dataset.items}
        judge = await self.judge(context)
        limit = asyncio.Semaphore(self.config.concurrency)
        kept = await context.answers.begin(
            context.run_id, self.node_id, len(predictions.first_run())
        )
        try:
            # The first silent judge call cancels the others.
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(
                        self._row(
                            judge, limit, row, fields.get(row.item_id, {}), context
                        )
                    )
                    for row in predictions.first_run()
                    if (row.item_id, 0) not in kept
                ]
        except ExceptionGroup as failed:
            raise failed.exceptions[0] from None
        rows = [Prediction.model_validate(row) for row in kept.values()]
        rows += [task.result() for task in tasks]
        passed = {row.item_id: row.output == "good" for row in rows}
        return {
            "rate": RateBuilder().of(self.METRIC, sum(passed.values()), len(passed)),
            "scores": Scores(name=self.METRIC, model=predictions.model, passed=passed),
            "judgements": Predictions(
                model=judge.name,
                prompt=self.METRIC,
                dataset_hash=dataset.content_hash,
                reruns=1,
                rows=rows,
            ),
        }

    async def _row(
        self,
        judge: Judge,
        limit: asyncio.Semaphore,
        row: Prediction,
        fields: dict[str, Any],
        context: RunContext,
    ) -> Prediction:
        judged = Prediction(
            item_id=row.item_id, rerun=0, output="bad", expected=None, latency_s=None
        )
        if row.output is None:
            judged.error = "no answer to judge"
            return judged
        async with limit:
            verdict = await judge.verdict(
                JudgedAnswer(
                    item_id=row.item_id,
                    fields=fields,
                    expected=row.expected,
                    answer=row.output,
                )
            )
        judged = judged.model_copy(
            update={
                "output": "good" if verdict.good else "bad",
                "latency_s": verdict.latency_s,
                "prompt_tokens": verdict.prompt_tokens,
                "completion_tokens": verdict.completion_tokens,
            }
        )
        await context.answers.add(
            context.run_id, self.node_id, row.item_id, 0, judged.model_dump(mode="json")
        )
        return judged


class ModelJudgeConfig(NodeConfig):
    judge_model: str = Field(
        min_length=1, description="A model of the gateway, not the tested one"
    )
    question: str = Field(
        default="Is the answer correct?",
        min_length=5,
        max_length=2000,
        description="A question with the answer yes for a good answer",
    )
    concurrency: int = Field(default=2, ge=1, le=16)


class ModelJudgeNode(JudgingNode):
    """Share of answers that a second model finds good."""

    METRIC = "judge"
    spec = NodeSpec(
        type="model_judge",
        title="Model as judge",
        category="check",
        description="A second model says yes or no about each answer.",
        inputs=JudgingNode.PORTS_IN,
        outputs=JudgingNode.PORTS_OUT,
        timeout_s=3600,
    )
    config_model = ModelJudgeConfig
    config: ModelJudgeConfig

    async def judge(self, context: RunContext) -> Judge:
        return ModelJudge(
            self.resources["chat_client"], self.config.judge_model, self.config.question
        )


class ServiceCheckConfig(NodeConfig):
    service: str = Field(
        min_length=1, description="The name of a check service of the project"
    )
    concurrency: int = Field(default=4, ge=1, le=16)


class ServiceCheckNode(JudgingNode):
    """Share of answers that your own service finds good."""

    METRIC = "service"
    spec = NodeSpec(
        type="service_check",
        title="Your own service",
        category="check",
        description="Your web service says pass or not for each answer.",
        inputs=JudgingNode.PORTS_IN,
        outputs=JudgingNode.PORTS_OUT,
        timeout_s=3600,
    )
    config_model = ServiceCheckConfig
    config: ServiceCheckConfig

    async def judge(self, context: RunContext) -> Judge:
        return await self.resources["check_services"].judge(
            context.run_id, self.config.service
        )
