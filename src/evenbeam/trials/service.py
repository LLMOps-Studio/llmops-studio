"""Asks one model one question, for the Try models page.

The page asks its models one after the other, so that they do not share the
GPU and the times are fair. The question and the answer are not stored; the
project's daily limits and its provider rules apply.
"""

import httpx

from evenbeam.auth import AccessPolicy, Principal
from evenbeam.client.gateway import GatewayChatClient
from evenbeam.client.models import ChatMessage, ChatReply
from evenbeam.db import Database
from evenbeam.projects import ProjectScope
from evenbeam.providers import ProviderService
from evenbeam.quotas import QuotaService

from .errors import ModelCallError
from .models import TrialAnswer, TrialQuestion


class TrialService:
    PERMISSION = "run.create"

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

    async def ask(
        self, principal: Principal, project: str, body: TrialQuestion
    ) -> TrialAnswer:
        async with self._database.session() as session:
            row = await self._scope.require(
                session, principal, project, self.PERMISSION
            )
            project_id = row.id
        await self._providers.check(principal, project_id, {body.model})
        await self._quotas.check(principal, project_id)
        reply = await self._chat(body)
        tokens = (reply.prompt_tokens or 0) + (reply.completion_tokens or 0)
        await self._quotas.add(project_id, 1, tokens)
        return TrialAnswer(
            model=body.model,
            output=reply.output,
            latency_s=reply.latency_s,
            ttft_s=reply.ttft_s,
            prompt_tokens=reply.prompt_tokens,
            completion_tokens=reply.completion_tokens,
            tokens_per_s=self._speed(reply),
        )

    async def _chat(self, body: TrialQuestion) -> ChatReply:
        messages = [ChatMessage(role="user", content=body.question)]
        if body.system.strip():
            messages.insert(0, ChatMessage(role="system", content=body.system))
        try:
            return await self.chat_client.chat(
                body.model, messages, body.temperature, body.max_tokens
            )
        except httpx.HTTPStatusError as error:
            raise ModelCallError(self._reason(error.response)) from error
        except (httpx.HTTPError, OSError, ValueError, RuntimeError) as error:
            detail = str(error) or type(error).__name__
            raise ModelCallError(f"'{body.model}' did not answer: {detail}") from error

    @staticmethod
    def _reason(response: httpx.Response) -> str:
        try:
            return str(response.json()["error"]["message"])
        except (ValueError, KeyError, TypeError):
            return f"the gateway answered HTTP {response.status_code}"

    @staticmethod
    def _speed(reply: ChatReply) -> float | None:
        """Tokens per second of the text, without the wait for the first one."""
        if not reply.completion_tokens:
            return None
        seconds = reply.latency_s - (reply.ttft_s or 0.0)
        if seconds <= 0:
            seconds = reply.latency_s
        return round(reply.completion_tokens / seconds, 1) if seconds > 0 else None
