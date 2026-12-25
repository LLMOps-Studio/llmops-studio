"""The limits and the headers that every request gets."""

import pytest
from engine_fakes import FakeCatalog
from studio_client import StudioTestClient

from evenbeam.hardening import BodyLimit


class TestHardening:
    @pytest.fixture
    def client(self, tmp_path):
        with StudioTestClient.admin(tmp_path, FakeCatalog.build()) as (client, _):
            yield client

    @staticmethod
    def endless(megabytes: int):
        for _ in range(megabytes):
            yield b" " * 1024 * 1024

    def test_a_large_body_is_refused(self, client, monkeypatch):
        monkeypatch.setattr(BodyLimit, "MAX_BYTES", 1024 * 1024)
        told = client.post("/api/v1/prompts", content=b"x" * (1024 * 1024 + 1))
        assert (told.status_code, told.json()["error"]["code"]) == (413, "too_large")

    def test_a_body_without_a_size_is_counted(self, client, monkeypatch):
        monkeypatch.setattr(BodyLimit, "MAX_BYTES", 1024 * 1024)
        response = client.post("/api/v1/prompts", content=self.endless(3))
        assert response.status_code == 413

    def test_an_answer_is_never_a_page(self, client):
        headers = client.get("/api/v1/me").headers
        assert headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in headers["content-security-policy"]
        assert headers["cache-control"] == "no-store"
        assert headers["x-frame-options"] == "DENY"

    def test_no_other_origin_may_read(self, client):
        headers = client.get(
            "/api/v1/me", headers={"Origin": "http://localhost:3000"}
        ).headers
        assert "access-control-allow-origin" not in headers
