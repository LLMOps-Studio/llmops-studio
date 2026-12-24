"""Deactivation of users and changes of passwords."""

import io

import pytest
from fastapi.testclient import TestClient
from studio_client import StudioTestClient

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
    def test_an_admin_resets_a_password(self, pair):
        admin, lena, _ = pair
        path = "/api/v1/users/lena/password"
        assert admin.put(path, json={"password": "short"}).status_code == 422
        assert admin.put(path, json={"password": NEW}).status_code == 204
        assert lena.get("/api/v1/me").status_code == 401
        assert sign_in(admin, "lena", PASSWORD) == 401
        assert sign_in(admin, "lena", NEW) == 200
        audit = admin.get("/api/v1/audit?action=user.password_reset")
        assert audit.json()[0]["target"] == "user:lena"
        assert NEW not in audit.text

    def test_a_reset_is_for_admins_and_for_other_users(self, pair):
        admin, lena, _ = pair
        body = {"password": NEW}
        assert lena.put("/api/v1/users/admin/password", json=body).status_code == 403
        assert admin.put("/api/v1/users/admin/password", json=body).status_code == 409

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
