"""Messages when a person must act, and each morning."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from gate_setup import AGENT, GateStudio
from outside import Outside
from sqlalchemy import update

from evenbeam.db.tables import GateRunRow
from evenbeam.gates import GateTrigger
from evenbeam.messages.format import MessageFormat

TEAM = "/api/v1/teams/support/messages"
PROJECT = "/api/v1/projects/support/messages"
URL = "https://hooks.example.com/services/T1/secret"


class TestMessages:
    @pytest.fixture
    def gates(self, tmp_path):
        with GateStudio.open(tmp_path) as setup:
            setup.outside = Outside(setup.studio)
            yield setup

    def texts(self, gates) -> list[str]:
        gates.admin.portal.call(gates.studio.messages.close)
        return [body["text"] for body in gates.outside.bodies]

    def night(self, gates) -> None:
        gates.admin.portal.call(gates.studio.revalidation.night)
        gates.admin.portal.call(gates.studio.runs.wait_idle)

    def test_address_is_never_shown_and_needs_the_admin(self, gates):
        lead = gates.users["lead"]
        saved = lead.put(TEAM, json={"url": URL}).json()
        assert (saved["host"], saved["state"]) == ("hooks.example.com", "asked")
        assert "secret" not in lead.get(TEAM).text
        assert "did not allow" in lead.post(f"{TEAM}/test").json()["last_error"]
        gates.admin.put(
            "/api/v1/admin/outbound/hooks.example.com", json={"state": "allowed"}
        )
        tested = lead.post(f"{TEAM}/test").json()
        assert tested["last_error"] == "" and tested["last_sent_at"]
        assert self.texts(gates) == ["Evenbeam: test message for team Support"]
        assert gates.users["viewer"].put(TEAM, json={"url": URL}).status_code == 403

    def test_candidate_waits_once(self, gates):
        gates.admin.put(TEAM, json={"url": URL})
        number = gates.version("good")
        gates.gate(number)
        assert self.texts(gates) == []  # a dev version asks nobody
        # The admin client has the loop of the app: the others close theirs
        # with each request, and the message goes out after the answer.
        gates.admin.post(
            f"{AGENT}/versions/{number}/stage", json={"stage": "candidate"}
        )
        gates.gate(number, force=True)
        (text,) = self.texts(gates)
        assert text.startswith("support/triage@v1 passed its gate and waits")

    def test_live_version_that_fails_at_night(self, gates):
        gates.admin.put(TEAM, json={"url": URL})
        number = gates.version("good")
        gates.gate(number)
        gates.promote(number)
        self.texts(gates)
        gates.outside.requests.clear()
        gates.studio.catalog._resources["chat_client"] = Broken()
        gates.admin.portal.call(self.start_nightly, gates, number)
        gates.admin.portal.call(gates.studio.runs.wait_idle)
        assert self.texts(gates) == [
            "support/triage@v1 is live and its nightly gate says ERROR."
        ]

    @staticmethod
    async def start_nightly(gates, number):
        from evenbeam.auth import Principal
        from evenbeam.gates import GateRequest

        await gates.studio.gates.start(
            Principal.system(),
            "support",
            "triage",
            number,
            GateRequest(suite="tickets", force=True),
            trigger=GateTrigger.NIGHTLY,
        )

    def test_project_has_its_own_choice(self, gates):
        gates.admin.put(TEAM, json={"url": URL, "morning": True})
        assert gates.admin.get(PROJECT).json()["way"] == "team"
        send = gates.studio.messages
        project = gates.project_id()

        gates.admin.put(PROJECT, json={"way": "inbox"})
        gates.admin.portal.call(send.tell, project, "one", "/x")
        assert self.texts(gates) == []

        own = {"way": "own", "url": "https://checks.example.com/hook"}
        gates.admin.put(PROJECT, json=own)
        gates.admin.portal.call(send.tell, project, "two", "/x")
        assert [r.headers["host"] for r in gates.outside.requests] == [
            "checks.example.com"
        ]
        gates.admin.put(PROJECT, json={"way": "own", "also_team": True})
        gates.admin.portal.call(send.tell, project, "three", "/x")
        assert len(gates.outside.requests) == 3

    def test_morning_and_not_checked(self, gates):
        gates.admin.put(TEAM, json={"url": URL, "morning": True})
        number = gates.version("good")
        gates.gate(number)
        gates.promote(number)
        gates.admin.put(f"{AGENT}/gate-settings", json={"suite": "tickets"})
        self.texts(gates)
        gates.outside.requests.clear()
        gates.admin.portal.call(gates.studio.messages.morning)
        assert self.texts(gates) == ["Good morning.\nSupport: 1 live; all checked"]

        gates.admin.portal.call(self.make_old, gates)
        entry = gates.admin.get("/api/v1/fleet").json()[0]
        assert (entry["failing"], entry["not_checked"]) == (False, True)
        assert entry["last_passed_at"]
        # The night finds the same inputs: that is a fresh proof.
        self.night(gates)
        assert gates.admin.get("/api/v1/fleet").json()[0]["not_checked"] is False

    @staticmethod
    async def make_old(gates):
        async with gates.studio.database.session() as session, session.begin():
            await session.execute(
                update(GateRunRow).values(
                    created_at=datetime.now(UTC) - timedelta(hours=30)
                )
            )

    def test_broken_channel_does_not_break_a_gate(self, gates):
        gates.admin.put(TEAM, json={"url": URL})
        gates.outside.answer = lambda _: httpx.Response(500)
        number = gates.version("good")
        gates.gate(number)
        # The admin client has the loop of the app: the others close theirs
        # with each request, and the message goes out after the answer.
        gates.admin.post(
            f"{AGENT}/versions/{number}/stage", json={"stage": "candidate"}
        )
        self.texts(gates)
        assert "HTTP 500" in gates.admin.get(TEAM).json()["last_error"]


class Broken:
    async def chat(self, *_):
        raise ConnectionError("down")


class TestFormat:
    def test_each_product_gets_its_shape(self):
        assert MessageFormat.body("discord.com", "a") == {"content": "a"}
        assert MessageFormat.body("hooks.slack.com", "a") == {"text": "a"}
        card = MessageFormat.body("x.webhook.office.com", "a")
        assert card["attachments"][0]["content"]["body"][0]["text"] == "a"
