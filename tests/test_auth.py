import pytest
from engine_fakes import FakeCatalog
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

from evenbeam.auth import AccessPolicy, Principal, Role

WORKFLOW = {
    "workflow": {"name": "w", "nodes": [{"id": "src", "type": "source"}]},
}


@pytest.fixture
def studio(tmp_path):
    with StudioTestClient.admin(tmp_path, FakeCatalog.build()) as pair:
        yield pair


def anonymous(client: TestClient) -> TestClient:
    """A second client on the same app, without cookies or headers."""
    return TestClient(client.app)


class TestSignIn:
    def test_session_cookie_is_http_only_and_strict(self, tmp_path):
        with StudioTestClient.admin(tmp_path) as (client, _):
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": StudioTestClient.ADMIN_PASSWORD},
            )
        cookies = response.headers.get_list("set-cookie")
        session = next(c for c in cookies if c.startswith("studio_session="))
        csrf = next(c for c in cookies if c.startswith("studio_csrf="))
        assert "HttpOnly" in session and "SameSite=strict" in session
        assert "HttpOnly" not in csrf
        assert response.json()["is_admin"] is True

    def test_wrong_password_is_401_and_audited(self, studio):
        client, _ = studio
        response = anonymous(client).post(
            "/api/v1/auth/login", json={"username": "admin", "password": "wrong"}
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthenticated"

        entries = client.get("/api/v1/audit?action=auth.login_failed").json()
        assert [entry["target"] for entry in entries] == ["user:admin"]

    def test_audit_pages_go_back_with_before(self, studio):
        client, _ = studio
        for _ in range(3):
            anonymous(client).post(
                "/api/v1/auth/login", json={"username": "admin", "password": "wrong"}
            )
        first = client.get("/api/v1/audit?limit=2").json()
        older = client.get(f"/api/v1/audit?limit=2&before={first[-1]['id']}").json()
        assert len(first) == 2
        assert older and all(entry["id"] < first[-1]["id"] for entry in older)

    def test_unknown_user_gets_the_same_answer(self, studio):
        client, _ = studio
        response = anonymous(client).post(
            "/api/v1/auth/login", json={"username": "nobody", "password": "x"}
        )
        assert response.status_code == 401
        assert response.json()["error"]["message"] == "wrong username or password"

    def test_repeated_failures_are_throttled(self, studio):
        client, _ = studio
        other = anonymous(client)
        for _ in range(5):
            other.post(
                "/api/v1/auth/login", json={"username": "admin", "password": "x"}
            )
        # Even the right password waits now.
        response = other.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": StudioTestClient.ADMIN_PASSWORD},
        )
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0

    def test_logout_ends_the_session(self, studio):
        client, _ = studio
        assert client.post("/api/v1/auth/logout").status_code == 204
        client.cookies.clear()
        assert client.get("/api/v1/me").status_code == 401


class TestCsrf:
    def test_change_without_csrf_header_is_refused(self, studio):
        client, _ = studio
        del client.headers["X-CSRF-Token"]
        response = client.post("/api/v1/runs", json=WORKFLOW)

        assert response.status_code == 403
        assert response.json()["error"]["code"] == "csrf_failed"

    def test_wrong_csrf_token_is_refused(self, studio):
        client, _ = studio
        client.headers["X-CSRF-Token"] = "forged"
        assert client.post("/api/v1/runs", json=WORKFLOW).status_code == 403

    def test_read_needs_no_csrf_header(self, studio):
        client, _ = studio
        del client.headers["X-CSRF-Token"]
        assert client.get("/api/v1/runs").status_code == 200


class TestApiKeys:
    def test_key_is_shown_once_and_works_without_csrf(self, studio):
        client, _ = studio
        created = client.post("/api/v1/me/api-keys", json={"name": "ci"}).json()
        key, prefix = created["key"], created["prefix"]
        assert key.startswith(prefix + ".")

        listed = client.get("/api/v1/me/api-keys").json()
        assert [item["prefix"] for item in listed] == [prefix]
        assert "key" not in listed[0]

        bearer = anonymous(client)
        bearer.headers["Authorization"] = f"Bearer {key}"
        assert bearer.post("/api/v1/runs", json=WORKFLOW).status_code == 202

    def test_revoked_key_is_refused(self, studio):
        client, _ = studio
        created = client.post("/api/v1/me/api-keys", json={"name": "ci"}).json()
        assert (
            client.delete(f"/api/v1/me/api-keys/{created['prefix']}").status_code == 204
        )

        bearer = anonymous(client)
        bearer.headers["Authorization"] = f"Bearer {created['key']}"
        assert bearer.get("/api/v1/runs").status_code == 401


class TestAccess:
    def test_anonymous_cannot_read_runs(self, studio):
        client, _ = studio
        assert anonymous(client).get("/api/v1/runs").status_code == 401

    def test_user_without_a_team_runs_only_in_own_project(self, studio):
        client, _ = studio
        created = client.post(
            "/api/v1/users",
            json={"username": "eve", "password": "a-long-password-1"},
        )
        assert created.status_code == 201

        eve = anonymous(client)
        StudioTestClient.sign_in(eve, "eve", "a-long-password-1")
        # Without a team, eve works in her personal project only.
        assert eve.post("/api/v1/runs", json=WORKFLOW).status_code == 202
        client.post("/api/v1/teams", json={"slug": "ops", "name": "Ops"})
        assert eve.post("/api/v1/runs?project=ops", json=WORKFLOW).status_code == 404
        assert eve.get("/api/v1/audit").status_code == 403
        assert (
            eve.post(
                "/api/v1/users", json={"username": "mallory", "password": "x" * 12}
            ).json()["error"]["code"]
            == "forbidden"
        )

    def test_service_account_cannot_sign_in_with_a_password(self, studio):
        client, _ = studio
        client.post("/api/v1/users", json={"username": "ci-bot"})
        response = anonymous(client).post(
            "/api/v1/auth/login", json={"username": "ci-bot", "password": "anything"}
        )
        assert response.status_code == 401

    def test_short_password_is_rejected(self, studio):
        client, _ = studio
        response = client.post(
            "/api/v1/users", json={"username": "bob", "password": "short"}
        )
        assert response.status_code == 422


class TestPolicy:
    policy = AccessPolicy.load()

    def principal(self, roles: dict[str, Role], admin: bool = False) -> Principal:
        return Principal(
            user_id=1,
            username="u",
            display_name="u",
            is_admin=admin,
            roles=roles,
            via="session",
        )

    def test_roles_build_on_each_other(self):
        lead = self.policy.permissions(Role.LEAD)
        engineer = self.policy.permissions(Role.ENGINEER)
        viewer = self.policy.permissions(Role.VIEWER)
        assert viewer < engineer < lead

    def test_role_counts_only_in_its_team(self):
        user = self.principal({"support": Role.ENGINEER, "ops": Role.VIEWER})
        assert self.policy.allows(user, "gate.run", "support")
        assert not self.policy.allows(user, "gate.run", "ops")
        assert not self.policy.allows(user, "gate.run", "knowledge")
        assert self.policy.allows(user, "gate.run", None)

    def test_lead_cannot_do_admin_only_actions(self):
        lead = self.principal({"support": Role.LEAD})
        assert self.policy.allows(lead, "version.promote", "support")
        assert not self.policy.allows(lead, "gate.override", "support")
        assert not self.policy.allows(lead, "audit.read", None)

    def test_admin_may_do_everything(self):
        admin = self.principal({}, admin=True)
        assert self.policy.allows(admin, "gate.override", "support")
        assert self.policy.allows(admin, "version.promote", "any-team")
