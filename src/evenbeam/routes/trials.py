"""One question to one model: ``/api/v1/projects/{slug}/try``."""

from fastapi import APIRouter, Request

from evenbeam.auth import Authenticator
from evenbeam.trials import TrialAnswer, TrialQuestion, TrialService


class TrialRoutes:
    def __init__(self, service: TrialService, authenticator: Authenticator) -> None:
        self._service = service
        self._auth = authenticator
        self.router = APIRouter(prefix="/api/v1", tags=["models"])
        self.router.add_api_route(
            "/projects/{slug}/try",
            self.ask,
            methods=["POST"],
            response_model=TrialAnswer,
        )

    async def ask(
        self, slug: str, body: TrialQuestion, request: Request
    ) -> TrialAnswer:
        """Ask one model one question. The answer is not stored; it counts in
        the daily limits of the project."""
        return await self._service.ask(await self._auth.principal(request), slug, body)
