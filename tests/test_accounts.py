"""Deactivation of users and changes of passwords."""

import io
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

from evenbeam.auth import PasswordLinkService
from evenbeam.auth.reset import PasswordResetCommand

PASSWORD = "a-long-password-1"
NEW = "another-password-2"


@pytest.fixture
def pair(tmp_path):
    """The admin and lena, a user with a session."""
    with StudioTestClient.admin(tmp_path) as (admin, studio):
        admin.post("/api/v1/users", json={"username": "lena", "password": PASSWORD})
        lena = TestClient(admin.app)
        StudioTestClient.sign_in(lena, "lena", PASSWORD)
        yield admin, lena, studio


def sign_in(client: TestClient, username: str, password: str) -> int:
    return (
        TestClient(client.app)
        .post("/api/v1/auth/login", json={"username": username, "password": password})
        .status_code
    )


class TestDeactivation:
    def test_a_deactivated_user_loses_sessions_and_keys(self, pair):
        admin, lena, _ = pair
        key = lena.post("/api/v1/me/api-keys", json={"name": "ci"}).json()["key"]
        bearer = {"Authorization": f"Bearer {key}"}
        assert TestClient(admin.app).get("/api/v1/me", headers=bearer).is_success

        done = admin.patch("/api/v1/users/lena", json={"is_active": False})
        assert done.status_code == 200 and done.json()["is_active"] is False
        assert lena.get("/api/v1/me").status_code == 401
        client = TestClient(admin.app)
        assert client.get("/api/v1/me", headers=bearer).status_code == 401
        assert sign_in(admin, "lena", PASSWORD) == 401

        entry = admin.get("/api/v1/audit?action=user.deactivate").json()[0]
        assert entry["target"] == "user:lena"
        assert entry["detail"] == {"revoked_keys": 1}

    def test_an_activated_user_signs_in_but_old_keys_stay_revoked(self, pair):
        admin, lena, _ = pair
        key = lena.post("/api/v1/me/api-keys", json={"name": "ci"}).json()["key"]
        admin.patch("/api/v1/users/lena", json={"is_active": False})
        admin.patch("/api/v1/users/lena", json={"is_active": True})
        assert sign_in(admin, "lena", PASSWORD) == 200
        old = TestClient(admin.app).get(
            "/api/v1/me", headers={"Authorization": f"Bearer {key}"}
        )
        assert old.status_code == 401

    def test_admins_only_and_never_yourself(self, pair):
        admin, lena, _ = pair
        body = {"is_active": False}
        assert lena.patch("/api/v1/users/admin", json=body).status_code == 403
        assert admin.patch("/api/v1/users/admin", json=body).status_code == 409
        assert admin.patch("/api/v1/users/nobody", json=body).status_code == 404


class TestPasswords:
    def link(self, admin, username: str = "lena") -> str:
        made = admin.post(f"/api/v1/users/{username}/password-link")
        assert made.status_code == 201, made.text
        return f"/api/v1/password-links/{made.json()['token']}"

    def test_a_link_changes_nothing_until_the_user_uses_it(self, pair):
        admin, lena, _ = pair
        path = self.link(admin)
        assert lena.get("/api/v1/me").status_code == 200
        assert sign_in(admin, "lena", PASSWORD) == 200
        guest = TestClient(admin.app)
        assert guest.get(path).json()["username"] == "lena"
        assert guest.get(path).json()["first"] is False
        assert guest.post(path, json={"password": "short"}).status_code == 422
        used = guest.post(path, json={"password": NEW})
        assert used.status_code == 200, used.text
        assert guest.get("/api/v1/me").json()["username"] == "lena"
        assert lena.get("/api/v1/me").status_code == 401
        assert sign_in(admin, "lena", PASSWORD) == 401
        # One time only.
        assert guest.get(path).status_code == 404
        assert guest.post(path, json={"password": PASSWORD}).status_code == 404
        # The user sees who made the link, until they say that they read it.
        (record,) = guest.get("/api/v1/me/password-links").json()
        assert record["created_by"] == "admin" and record["used_at"]
        assert record["seen_at"] is None and record["open"] is False
        StudioTestClient.sign_in(guest, "lena", NEW)
        assert guest.post("/api/v1/me/password-links/seen").status_code == 204
        assert guest.get("/api/v1/me/password-links").json()[0]["seen_at"]
        audit = admin.get("/api/v1/audit?action=user.password_change").json()[0]
        assert audit["detail"]["link_by"] == "admin"

    def test_the_user_can_say_no(self, pair):
        admin, lena, _ = pair
        path = self.link(admin)
        assert lena.get("/api/v1/me/password-links").json()[0]["open"] is True
        assert lena.post("/api/v1/me/password-links/cancel").status_code == 204
        assert lena.post("/api/v1/me/password-links/cancel").status_code == 409
        assert TestClient(admin.app).get(path).status_code == 404
        assert sign_in(admin, "lena", PASSWORD) == 200

    def test_a_newer_link_or_password_stops_the_older_link(self, pair):
        admin, lena, _ = pair
        first, second = self.link(admin), self.link(admin)
        guest = TestClient(admin.app)
        assert guest.get(first).status_code == 404
        assert guest.get(second).status_code == 200
        lena.put("/api/v1/me/password", json={"current": PASSWORD, "password": NEW})
        assert guest.get(second).status_code == 404

    def test_a_link_gets_too_old(self, pair, monkeypatch):
        admin, _, _ = pair
        monkeypatch.setattr(PasswordLinkService, "TTL", timedelta(seconds=-1))
        path = self.link(admin)
        used = TestClient(admin.app).post(path, json={"password": NEW})
        assert used.status_code == 404

    def test_links_are_for_admins_and_for_other_active_users(self, pair):
        admin, lena, _ = pair
        path = "/api/v1/users/{}/password-link"
        assert lena.post(path.format("admin")).status_code == 403
        assert admin.post(path.format("admin")).status_code == 409
        assert admin.post(path.format("nobody")).status_code == 404
        # No admin sets a password directly any more.
        old = admin.put("/api/v1/users/lena/password", json={"password": NEW})
        assert old.status_code in (404, 405)
        admin.patch("/api/v1/users/lena", json={"is_active": False})
        assert admin.post(path.format("lena")).status_code == 409

    def test_a_new_user_sets_the_first_password(self, pair):
        admin, _, _ = pair
        admin.post("/api/v1/users", json={"username": "ali"})
        path = self.link(admin, "ali")
        guest = TestClient(admin.app)
        assert guest.get(path).json()["first"] is True
        assert guest.post(path, json={"password": NEW}).status_code == 200
        assert sign_in(admin, "ali", NEW) == 200
        assert guest.get("/api/v1/me/password-links").json()[0]["seen_at"]

    def test_an_admin_signs_a_user_out_everywhere(self, pair):
        admin, lena, _ = pair
        assert lena.post("/api/v1/users/admin/sign-out").status_code == 403
        assert admin.post("/api/v1/users/lena/sign-out").status_code == 204
        assert lena.get("/api/v1/me").status_code == 401
        assert sign_in(admin, "lena", PASSWORD) == 200

    def test_a_user_changes_the_password_and_keeps_this_session(self, pair):
        admin, lena, _ = pair
        other = TestClient(admin.app)
        StudioTestClient.sign_in(other, "lena", PASSWORD)
        done = lena.put(
            "/api/v1/me/password", json={"current": PASSWORD, "password": NEW}
        )
        assert done.status_code == 204
        assert lena.get("/api/v1/me").status_code == 200
        assert other.get("/api/v1/me").status_code == 401
        assert sign_in(admin, "lena", NEW) == 200

    def test_a_wrong_current_password_counts_as_a_failed_sign_in(self, pair):
        _, lena, _ = pair
        body = {"current": "wrong", "password": NEW}
        for _ in range(5):
            assert lena.put("/api/v1/me/password", json=body).status_code == 422
        assert lena.put("/api/v1/me/password", json=body).status_code == 429

    def test_an_api_key_cannot_change_the_password(self, pair):
        admin, lena, _ = pair
        key = lena.post("/api/v1/me/api-keys", json={"name": "ci"}).json()["key"]
        done = TestClient(admin.app).put(
            "/api/v1/me/password",
            json={"current": PASSWORD, "password": NEW},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert done.status_code == 403

    def test_the_command_line_resets_an_admin(self, pair, monkeypatch, capsys):
        admin, _, studio = pair
        monkeypatch.setenv("STUDIO_DATABASE_URL", studio.config.database_url)
        monkeypatch.setattr("sys.stdin", io.StringIO(NEW + "\n"))
        assert PasswordResetCommand.entry(["admin"]) == 0
        assert NEW not in capsys.readouterr().out
        assert sign_in(admin, "admin", NEW) == 200

        monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
        assert PasswordResetCommand.entry(["admin"]) == 1
        monkeypatch.setattr("sys.stdin", io.StringIO(NEW + "\n"))
        assert PasswordResetCommand.entry(["nobody"]) == 1


class TestProfile:
    def test_a_user_changes_the_own_name(self, pair):
        admin, lena, _ = pair
        done = lena.patch("/api/v1/me", json={"display_name": "  Lena   Berg "})
        assert (done.status_code, done.json()["display_name"]) == (200, "Lena Berg")
        assert lena.get("/api/v1/me").json()["display_name"] == "Lena Berg"
        entry = admin.get("/api/v1/audit?action=user.profile_change").json()[0]
        assert entry["target"] == "user:lena"

    @pytest.mark.parametrize("name", ["", "   ", "a\u0000b", "x" * 201])
    def test_a_bad_name_is_refused(self, pair, name):
        _, lena, _ = pair
        done = lena.patch("/api/v1/me", json={"display_name": name})
        assert done.status_code == 422

    def test_an_api_key_does_not_change_it(self, pair):
        admin, lena, _ = pair
        key = lena.post("/api/v1/me/api-keys", json={"name": "ci"}).json()["key"]
        done = TestClient(admin.app).patch(
            "/api/v1/me",
            json={"display_name": "Other"},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert done.status_code == 403


class TestAuditFilter:
    def test_by_person_and_time(self, pair):
        client, _, _ = pair
        entries = client.get("/api/v1/audit", params={"actor": "admin"}).json()
        assert "user.create" in [entry["action"] for entry in entries]
        mine = client.get("/api/v1/audit", params={"actor": "lena"}).json()
        assert {entry["actor"] for entry in mine} == {"lena"}
        old = {"until": "2020-01-01T00:00:00Z"}
        assert client.get("/api/v1/audit", params=old).json() == []
        new = {"since": "2020-01-01T00:00:00Z"}
        assert client.get("/api/v1/audit", params=new).json()
        bad = client.get("/api/v1/audit", params={"since": "2020-01-01T00:00:00"})
        assert bad.status_code == 422
