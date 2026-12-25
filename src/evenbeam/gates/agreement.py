"""Does the judge say the same as a person?

A judge goes into the gate after a lead looked at some answers of the last
gate, said good or bad, and compared it with the judge.
"""

from sqlalchemy import select

from evenbeam.agents import RegistryService
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.gateway import GatewayChatClient
from evenbeam.db import Database
from evenbeam.db.tables import AgentVersionRow, GateRunRow, NodeRunRow
from evenbeam.errors import ConflictError, NotFoundError
from evenbeam.judging import JudgedAnswer, JudgeSilentError, ModelJudge
from evenbeam.nodes.payloads import Dataset, Predictions
from evenbeam.projects import ProjectScope
from evenbeam.providers import ProviderService
from evenbeam.quotas import QuotaService

from .models import JudgeOpinion, JudgeQuestion, JudgeSample, JudgeSamples


class JudgeAgreementService:
    READ = "agent.read"
    ASK = "agent.update"
    SAMPLES = 10

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        chat_client: GatewayChatClient,
        providers: ProviderService,
        quotas: QuotaService,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self.chat_client = chat_client
        self._providers = providers
        self._quotas = quotas

    async def samples(
        self, principal: Principal, project: str | None, agent: str
    ) -> JudgeSamples:
        """Answers of the last gate, from the whole dataset."""
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, self.READ, write=False
            )
            found = await RegistryService.find_agent(session, row, agent)
            gate = await session.scalar(
                select(GateRunRow)
                .join(
                    AgentVersionRow, AgentVersionRow.id == GateRunRow.agent_version_id
                )
                .where(
                    AgentVersionRow.agent_id == found.id,
                    GateRunRow.summary.is_not(None),
                    GateRunRow.run_id.is_not(None),
                )
                .order_by(GateRunRow.created_at.desc(), GateRunRow.id.desc())
                .limit(1)
            )
            if gate is None:
                return JudgeSamples(gate_id=None, samples=[])
            nodes = {
                node.node_id: node.outputs or {}
                for node in await session.scalars(
                    select(NodeRunRow).where(
                        NodeRunRow.run_id == gate.run_id,
                        NodeRunRow.node_id.in_(["dataset", "candidate_generate"]),
                    )
                )
            }
        try:
            dataset = Dataset.model_validate(nodes["dataset"]["dataset"])
            answers = Predictions.model_validate(
                nodes["candidate_generate"]["predictions"]
            )
        except (KeyError, ValueError):
            return JudgeSamples(gate_id=gate.id, samples=[])
        fields = {item.id: item.fields for item in dataset.items}
        rows = [answer for answer in answers.first_run() if answer.output]
        # Evenly over the dataset: the first rows are often alike.
        step = max(1, len(rows) // self.SAMPLES)
        return JudgeSamples(
            gate_id=gate.id,
            samples=[
                JudgeSample(
                    item_id=answer.item_id,
                    fields=fields.get(answer.item_id, {}),
                    expected=answer.expected,
                    answer=answer.output or "",
                )
                for answer in rows[::step][: self.SAMPLES]
            ],
        )

    async def ask(
        self,
        principal: Principal,
        project: str | None,
        agent: str,
        body: JudgeQuestion,
    ) -> JudgeOpinion:
        """What the judge says about one of the samples."""
        async with self._database.session() as session:
            row = await self._scope.require(session, principal, project, self.ASK)
            project_id = row.id
        samples = await self.samples(principal, project, agent)
        sample = next((s for s in samples.samples if s.item_id == body.item_id), None)
        if sample is None:
            raise NotFoundError(f"'{body.item_id}' is not an answer of the last gate")
        await self._providers.check(principal, project_id, {body.model})
        await self._quotas.check(principal, project_id)
        judge = ModelJudge(self.chat_client, body.model, body.question)
        try:
            verdict = await judge.verdict(JudgedAnswer(**sample.model_dump()))
        except JudgeSilentError as error:
            raise ConflictError(str(error)) from error
        tokens = (verdict.prompt_tokens or 0) + (verdict.completion_tokens or 0)
        await self._quotas.add(project_id, 1, tokens)
        return JudgeOpinion(item_id=body.item_id, good=verdict.good, text=verdict.text)
