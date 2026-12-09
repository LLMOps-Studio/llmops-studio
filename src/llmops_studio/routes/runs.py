"""Workflow runs: ``/api/v1/runs``."""

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from llmops_studio.auth import AccessPolicy, Authenticator
from llmops_studio.runs import (
    RunAccepted,
    RunComparison,
    RunEventStream,
    RunRecord,
    RunRequest,
    RunService,
    RunSummary,
    VersionSpecDraft,
)


class RunRoutes:
    def __init__(
        self,
        service: RunService,
        stream: RunEventStream,
        authenticator: Authenticator,
        policy: AccessPolicy,
    ) -> None:
        self._service = service
        self._stream = stream
        self._auth = authenticator
        self._policy = policy
        self.router = APIRouter(prefix="/api/v1/runs", tags=["runs"])
        self.router.add_api_route(
            "",
            self.start_run,
            methods=["POST"],
            status_code=202,
            response_model=RunAccepted,
        )
        self.router.add_api_route(
            "", self.list_runs, methods=["GET"], response_model=list[RunSummary]
        )
        self.router.add_api_route(
            "/compare",
            self.compare,
            methods=["GET"],
            response_model=RunComparison,
        )
        self.router.add_api_route(
            "/{run_id}", self.get_run, methods=["GET"], response_model=RunRecord
        )
        self.router.add_api_route(
            "/{run_id}/version-spec",
            self.version_spec,
            methods=["GET"],
            response_model=VersionSpecDraft,
        )
        self.router.add_api_route(
            "/{run_id}/events",
            self.stream_events,
            methods=["GET"],
            response_class=StreamingResponse,
        )

    async def start_run(self, body: RunRequest, request: Request) -> RunAccepted:
        """Validate and start a run. The run continues after the response."""
        await self._require(request, "run.create")
        return await self._service.start(body)

    async def list_runs(
        self,
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        workflow_id: int | None = None,
    ) -> list[RunSummary]:
        """The newest runs; with ``workflow_id``, only the runs of that saved
        workflow."""
        await self._require(request, "run.read")
        return await self._service.list(limit, workflow_id)

    async def compare(
        self, request: Request, a: str = Query(), b: str = Query()
    ) -> RunComparison:
        """Two runs side by side: config differences of the nodes with the
        same id, and the rates, latency and lab numbers of their outputs."""
        await self._require(request, "run.read")
        return await self._service.compare(a, b)

    async def get_run(self, run_id: str, request: Request) -> RunRecord:
        await self._require(request, "run.read")
        return await self._service.get(run_id)

    async def version_spec(self, run_id: str, request: Request) -> VersionSpecDraft:
        """An agent version spec from the model, prompt and RAG nodes of a run;
        ``missing`` names what the run does not have."""
        await self._require(request, "run.read")
        return await self._service.version_spec(run_id)

    async def stream_events(self, run_id: str, request: Request) -> StreamingResponse:
        """Live progress as server-sent events (snapshot, node events,
        run_finished)."""
        await self._require(request, "run.read")
        await self._service.get(run_id)  # 404 before the stream starts
        return StreamingResponse(
            self._stream.events(run_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def _require(self, request: Request, permission: str) -> None:
        # Workflow runs are not bound to a team yet: the permission in any
        # team is enough. Gate runs of an agent check its team.
        self._policy.require(await self._auth.principal(request), permission)
