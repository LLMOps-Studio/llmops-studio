"""What a copy of the database shows without the key file."""

import sqlite3

import pytest
from sqlalchemy import text
from studio_client import StudioTestClient
from team_world import Team

from evenbeam.db import Sealer
from evenbeam.db.sealed import Seal

SUPPORT = {"project": "support"}


class TestSealed:
    @pytest.fixture
    def world(self, tmp_path):
        with StudioTestClient.admin(tmp_path, uploads_dir=str(tmp_path / "up")) as (
            admin,
            studio,
        ):
            yield Team(admin), studio, tmp_path

    @staticmethod
    def write(team: Team) -> None:
        team["lena"].patch("/api/v1/me", json={"display_name": "Lena Berg"})
        note = {"target_kind": "agent", "target": "bot", "body": "a secret remark"}
        made = team["lena"].post("/api/v1/notes", params=SUPPORT, json=note)
        assert made.status_code == 201, made.text

    @staticmethod
    def raw(studio) -> str:
        path = studio.config.database_url.split("///")[1]
        with sqlite3.connect(path) as connection:
            return "\n".join(connection.iterdump())

    def test_the_database_shows_no_name_and_no_text(self, world) -> None:
        team, studio, _ = world
        self.write(team)
        dump = self.raw(studio)
        assert "Lena Berg" not in dump
        assert "a secret remark" not in dump
        assert team["lena"].get("/api/v1/me").json()["display_name"] == "Lena Berg"
        (note,) = team["lena"].get("/api/v1/notes", params=SUPPORT).json()
        assert note["body"] == "a secret remark"

    def test_rows_of_an_earlier_release(self, world) -> None:
        team, studio, _ = world
        self.write(team)
        portal = team.admin.portal
        portal.call(self.make_plain, studio)
        assert "Old Name" in self.raw(studio)
        assert portal.call(Sealer(studio.database).run) >= 2
        assert "Old Name" not in self.raw(studio)
        assert "old reason" not in self.raw(studio)
        assert team["lena"].get("/api/v1/me").json()["display_name"] == "Old Name"
        assert portal.call(Sealer(studio.database).run) == 0

    def test_without_the_key_the_pages_still_open(self, world) -> None:
        team, studio, tmp_path = world
        self.write(team)
        (tmp_path / "up" / ".secrets" / "studio.key").unlink()
        studio.box._fernet = None
        assert team["lena"].get("/api/v1/me").json()["display_name"] == Seal.UNREADABLE
        assert team.admin.get("/api/v1/audit").status_code == 200

    @staticmethod
    async def make_plain(studio) -> None:
        async with studio.database.session() as session, session.begin():
            for statement in (
                "UPDATE users SET display_name = 'Old Name' WHERE username = 'lena'",
                "UPDATE audit_log SET reason = 'old reason', detail = '{\"a\": 1}'",
                "DELETE FROM app_settings",
            ):
                await session.execute(text(statement))
