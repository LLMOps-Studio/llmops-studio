import shutil
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from gate_setup import AGENT, GateStudio
from sqlalchemy import update

from evenbeam.db.tables import GateRunRow

NIGHTS = "/api/v1/revalidation/nights"
PREVIEW = "/api/v1/revalidation/preview"


class FailOnce:
    """The first call fails with an error that the studio does not expect."""

    def __init__(self, call) -> None:
        self._call = call
        self._failed = False

    async def __call__(self, *args):
        if not self._failed:
            self._failed = True
            raise KeyError("secret detail")
        return await self._call(*args)


class NightlyStudio:
    """A production version with one PASS gate of its own suite."""

    def __init__(self, gates: GateStudio, folder) -> None:
        self.gates = gates
        self.suite_file = folder / "suites" / "extraction.yaml"
        shutil.copy(folder / "suites" / "tickets.yaml", self.suite_file)
        self.number = gates.version("good")
        assert gates.gate(self.number, suite="extraction")["verdict"] == "PASS"
        assert gates.promote(self.number) == 200

    def night(self) -> dict:
        response = self.gates.admin.post(NIGHTS)
        assert response.status_code == 201, response.text
        self.gates.admin.portal.call(self.gates.studio.runs.wait_idle)
        return self.gates.admin.get(f"{NIGHTS}/{response.json()['id']}").json()

    def age_gates(self, days: int) -> None:
        self.gates.admin.portal.call(self._age_gates, days)

    async def _age_gates(self, days: int) -> None:
        database = self.gates.studio.database
        async with database.session() as session, session.begin():
            await session.execute(
                update(GateRunRow).values(
                    created_at=datetime.now(UTC) - timedelta(days=days)
                )
            )

    def history(self) -> list[dict]:
        return self.gates.admin.get(f"{AGENT}/versions/{self.number}/gates").json()


class TestNight:
    def test_same_inputs_keep_the_last_result(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            calls = gates.models.calls
            report = studio.night()
            history = studio.history()
        assert (report["ran"], report["skipped"], report["errors"]) == (0, 1, 0)
        entry = report["entries"][0]
        assert entry["version"] == "support/triage@v1"
        assert entry["outcome"] == "skipped"
        assert entry["reason"].startswith("inputs unchanged since gate #")
        assert gates.models.calls == calls  # no model call
        assert len(history) == 1

    def test_an_old_gate_runs_again(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            studio.age_gates(days=8)
            calls = gates.models.calls
            report = studio.night()
            history = studio.history()
        entry = report["entries"][0]
        assert entry["outcome"] == "ran"
        assert "days old" in entry["reason"]
        assert entry["verdict"] == "PASS"
        assert gates.models.calls > calls  # forced: no reused result
        assert history[0]["trigger"] == "nightly"
        assert history[0]["created_by"] is None  # the system scheduler
        assert history[0]["baseline"] is None

    def test_a_changed_suite_is_pending_and_runs(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            assert gates.admin.get(PREVIEW).json() == []
            text = studio.suite_file.read_text(encoding="utf-8")
            studio.suite_file.write_text(
                text.replace(
                    "match: {min_ci_lower: 0.6}", "match: {min_ci_lower: 0.7}"
                ),
                encoding="utf-8",
            )
            pending = gates.admin.get(PREVIEW, params={"project": "support"}).json()
            report = studio.night()
            history = studio.history()
        assert [p["version"] for p in pending] == ["support/triage@v1"]
        assert [c["field"] for c in pending[0]["changes"]] == ["suite"]
        entry = report["entries"][0]
        assert entry["outcome"] == "ran"
        assert entry["reason"].startswith("suite ")
        assert [c["field"] for c in history[0]["changes"]] == ["suite"]

    def test_a_new_model_digest_is_listed_and_runs(self, tmp_path):
        """S16: ``ollama pull`` gives the model a new digest."""
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            gates.studio.gates.resolver.gateway.digests["good"] = "sha256:ccc"
            preview = gates.users["viewer"].get(PREVIEW).json()
            report = studio.night()
        assert [c["field"] for c in preview[0]["changes"]] == ["candidate.digest"]
        assert preview[0]["changes"][0]["after"] == "sha256:ccc"
        entry = report["entries"][0]
        assert entry["outcome"] == "ran"
        assert entry["reason"].startswith("candidate.digest ")

    def test_an_unexpected_error_does_not_stop_the_night(self, tmp_path, monkeypatch):
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            service = gates.studio.revalidation
            versions = gates.admin.portal.call(service._production)
            monkeypatch.setattr(
                service, "_production", AsyncMock(return_value=versions * 2)
            )
            check = FailOnce(gates.studio.gates.pending_changes)
            monkeypatch.setattr(gates.studio.gates, "pending_changes", check)
            report = studio.night()
        assert (report["errors"], report["skipped"]) == (1, 1)
        reasons = " ".join(entry["reason"] for entry in report["entries"])
        assert "unexpected error (KeyError)" in reasons
        assert "secret detail" not in reasons


class TestReports:
    def test_only_an_admin_starts_a_check(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            NightlyStudio(gates, tmp_path)
            refused = gates.users["lead"].post(NIGHTS)
        assert refused.status_code == 403

    def test_reports_show_the_projects_the_user_reads(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            studio = NightlyStudio(gates, tmp_path)
            night = studio.night()
            viewer = gates.users["viewer"].get(NIGHTS).json()
            outsider = gates.add_user("outsider", "member")
            gates.admin.delete("/api/v1/projects/support/members/outsider")
            other = outsider.get(f"{NIGHTS}/{night['id']}").json()
            missing = gates.admin.get(f"{NIGHTS}/999")
        assert viewer[0]["id"] == night["id"]
        assert viewer[0]["started_by"] == "admin"
        assert viewer[0]["skipped"] == 1
        assert other["entries"] == []
        assert missing.status_code == 404
