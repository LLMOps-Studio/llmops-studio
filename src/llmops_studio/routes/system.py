"""Service health: ``/health``."""

from fastapi import APIRouter


class SystemRoutes:
    def __init__(self) -> None:
        self.router = APIRouter(tags=["system"])
        self.router.add_api_route("/health", self.health, methods=["GET"])

    async def health(self) -> dict[str, str]:
        return {"status": "healthy", "service": "llmops-studio"}
