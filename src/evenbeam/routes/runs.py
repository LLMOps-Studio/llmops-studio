"""Workflow runs: ``/api/v1/runs``."""

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse

from evenbeam.auth import Authenticator
from evenbeam.runs import (
    QueuedRun,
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
    ) -> None:
        self._service = service
        self._stream = stream
        self._auth = authenticator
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
        # Before "/{run_id}": "queue" is not a run id.
        self.router.add_api_route(
            "/queue", self.queue, methods=["GET"], response_model=list[QueuedRun]
        )
        self.router.add_api_route(
            "/{run_id}", self.get_run, methods=["GET"], response_model=RunRecord
        )
        self.router.add_api_route(
            "/{run_id}/stop", self.stop_run, methods=["POST"], response_model=RunRecord
        )
        self.router.add_api_route(
            "/{run_id}/pause",
            self.pause_run,
            methods=["POST"],
            response_model=RunRecord,
        )
        self.router.add_api_route(
            "/{run_id}/resume",
            self.resume_run,
            methods=["POST"],
            status_code=202,
            response_model=RunAccepted,
        )
        self.router.add_api_route(
            "/{run_id}/continue",
            self.continue_run,
            methods=["POST"],
            status_code=202,
            response_model=RunAccepted,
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

    async def start_run(
        self, body: RunRequest, request: Request, project: str | None = None
    ) -> RunAccepted:
        """Validate and start a run in ``?project=`` (default: the user's
        personal project). The run continues after the response."""
        principal = await self._auth.principal(request)
        project_id = await self._service.project_id(
            principal, project, "run.create", body.workflow_version_id
        )
        return await self._service.start(body, project_id, principal)

    async def list_runs(
        self,
        request: Request,
        response: Response,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        workflow_id: int | None = None,
        project: str | None = None,
    ) -> list[RunSummary]:
        """The newest runs of ``?project=`` (without it, of every project);
        with ``workflow_id``, only the runs of that saved workflow. The
        X-Total-Count header has the count of all that match."""
        principal = await self._auth.principal(request)
        ids = await self._service.project_ids(principal, project)
        page = await self._service.list(limit, workflow_id, ids, offset)
        response.headers["X-Total-Count"] = str(page.total)
        return page.runs

    async def queue(
        self, request: Request, project: str | None = None
    ) -> list[QueuedRun]:
        """Queued runs of ``?project=`` (without it, of every project that
        the user reads) with their place in the whole queue."""
        return await self._service.queued(await self._auth.principal(request), project)

    async def compare(
        self, request: Request, a: str = Query(), b: str = Query()
    ) -> RunComparison:
        """Two runs side by side: config differences of the nodes with the
        same id, and the rates, latency and lab numbers of their outputs."""
        await self._readable(request, a, b)
        return await self._service.compare(a, b)

    async def get_run(self, run_id: str, request: Request) -> RunRecord:
        await self._readable(request, run_id)
        return await self._service.get(run_id)

    async def stop_run(self, run_id: str, request: Request) -> RunRecord:
        """Stop a queued or running run; 409 when it has already ended."""
        return await self._service.stop_run(await self._auth.principal(request), run_id)

    async def pause_run(self, run_id: str, request: Request) -> RunRecord:
        """Hold a queued or running run; it keeps its answers. 409 when it
        does not run."""
        return await self._service.pause_run(
            await self._auth.principal(request), run_id
        )

    async def resume_run(self, run_id: str, request: Request) -> RunAccepted:
        """Let a paused run go on, with the same id; 409 when it is not
        paused, or when its dataset changed."""
        return await self._service.resume_run(
            await self._auth.principal(request), run_id
        )

    async def continue_run(self, run_id: str, request: Request) -> RunAccepted:
        """Start a new run with the answers of one that stopped or failed;
        409 when it has none, or when its dataset changed."""
        return await self._service.continue_run(
            await self._auth.principal(request), run_id
        )

    async def version_spec(self, run_id: str, request: Request) -> VersionSpecDraft:
        """An agent version spec from the model, prompt and RAG nodes of a run;
        ``missing`` names what the run does not have."""
        await self._readable(request, run_id)
        return await self._service.version_spec(run_id)

    async def stream_events(self, run_id: str, request: Request) -> StreamingResponse:
        """Live progress as server-sent events (snapshot, node events,
        run_finished)."""
        await self._readable(request, run_id)  # 404 before the stream starts
        return StreamingResponse(
            self._stream.events(run_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def _readable(self, request: Request, *run_ids: str) -> None:
        principal = await self._auth.principal(request)
        for run_id in run_ids:
            await self._service.require_read(principal, run_id)
