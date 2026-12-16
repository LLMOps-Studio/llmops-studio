"""A team world for the Stage 3 tests (project roles, keys, notes)."""

from fastapi.testclient import TestClient
from studio_client import StudioTestClient

PASSWORD = "a-long-password-1"
AGENT = {"slug": "bot", "type": "chat"}


class Team:
    """Team "support" with the projects "support" (made with the team) and
    "triage". lena leads the team; can, murat and ali are members without a
    project role; burak is in team "knowledge"."""

    def __init__(self, admin: TestClient) -> None:
        self.admin = admin
        self.clients: dict[str, TestClient] = {"admin": admin}
        admin.post("/api/v1/teams", json={"slug": "support", "name": "Support"})
        admin.post("/api/v1/teams", json={"slug": "knowledge", "name": "Knowledge"})
        for username, team, role in (
            ("lena", "support", "lead"),
            ("can", "support", "engineer"),
            ("murat", "support", "engineer"),
            ("ali", "support", "engineer"),
            ("burak", "knowledge", "lead"),
        ):
            admin.post(
                "/api/v1/users", json={"username": username, "password": PASSWORD}
            )
            admin.put(f"/api/v1/teams/{team}/members/{username}", json={"role": role})
            client = TestClient(admin.app)
            StudioTestClient.sign_in(client, username, PASSWORD)
            self.clients[username] = client
        lena = self.clients["lena"]
        lena.post(
            "/api/v1/projects",
            json={"slug": "triage", "name": "Triage", "team": "support"},
        )
        lena.post("/api/v1/agents", params={"project": "support"}, json=AGENT)

    def __getitem__(self, username: str) -> TestClient:
        return self.clients[username]

    def give(self, project: str, username: str, role: str) -> int:
        return (
            self.clients["lena"]
            .put(f"/api/v1/projects/{project}/members/{username}", json={"role": role})
            .status_code
        )
