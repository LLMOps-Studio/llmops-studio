"""Workflow runs: ``/api/v1/runs``."""

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from llmops_studio.runs import (
    RunAccepted,
    RunEventStream,
    RunRecord,
    RunRequest,
    RunService,
    RunSummary,
)


class RunRoutes:
    def __init__(self, service: RunService, stream: RunEventStream) -> None:
        self._service = service
        self._stream = stream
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
            "/{run_id}", self.get_run, methods=["GET"], response_model=RunRecord
        )
        self.router.add_api_route(
            "/{run_id}/events",
            self.stream_events,
            methods=["GET"],
            response_class=StreamingResponse,
        )

    async def start_run(self, request: RunRequest) -> RunAccepted:
        """Validate and start a run. The run continues after the response."""
        return await self._service.start(request)

    async def list_runs(
        self, limit: int = Query(default=50, ge=1, le=500)
    ) -> list[RunSummary]:
        return await self._service.list(limit)

    async def get_run(self, run_id: str) -> RunRecord:
        return await self._service.get(run_id)

    async def stream_events(self, run_id: str) -> StreamingResponse:
        """Live progress as server-sent events (snapshot, node events,
        run_finished)."""
        await self._service.get(run_id)  # 404 before the stream starts
        return StreamingResponse(
            self._stream.events(run_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
