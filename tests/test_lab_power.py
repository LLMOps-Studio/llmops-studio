"""Labs on, when needed and off; lab nodes on datasets."""

import asyncio
import json

import httpx
import pytest
from studio_client import StudioTestClient

from evenbeam.client.labs import LabClient
from evenbeam.engine import RunContext
from evenbeam.labpower.switch import LabSwitch
from evenbeam.nodes import StudioCatalog
from evenbeam.nodes.payloads import Dataset, DatasetItem, ModelRef

LABS = "/api/v1/admin/labs"


class FakeSwitches:
    def __init__(self) -> None:
        self.modes: dict[str, dict] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        lab = request.url.host
        if request.method == "PUT":
            self.modes[lab] = json.loads(request.content)
        running = self.modes.get(lab, {}).get("mode") != "off"
        return httpx.Response(200, json={"running": running, "memory_mb": 300})


class TestLabPower:
    @pytest.fixture
    def world(self, tmp_path):
        with StudioTestClient.admin(tmp_path) as (admin, studio):
            switches = FakeSwitches()
            studio.lab_power.switch = LabSwitch(
                {
                    "schema": "http://schema-lab:8000",
                    "memory": "http://memory-lab:8000",
                },
                8010,
                httpx.MockTransport(switches.handle),
            )
            studio.lab_power._directory = studio.system.labs
            studio.system.labs.installed = self.installed
            yield admin, studio, switches

    @staticmethod
    async def installed(lab: str) -> bool:
        return True

    def test_a_change_reaches_the_switches_at_once(self, world):
        admin, studio, switches = world
        body = {"modes": {"schema": "needed", "memory": "off"}, "sleep_after_min": 5}
        report = admin.put(LABS, json=body).json()
        assert [(x["name"], x["mode"], x["running"]) for x in report["labs"]] == [
            ("memory", "off", False),
            ("schema", "needed", True),
        ]
        assert switches.modes["schema-lab"] == {"mode": "needed", "sleep_after_s": 300}
        assert admin.portal.call(studio.lab_power.off) == {"memory"}
        assert admin.put(LABS, json={"modes": {"x": "off"}}).status_code == 422

    def test_a_restarted_container_gets_its_mode_again(self, world):
        admin, studio, switches = world
        admin.put(LABS, json={"modes": {"memory": "off"}})
        switches.modes.clear()
        admin.portal.call(studio.lab_power.apply)
        assert switches.modes["memory-lab"]["mode"] == "off"


class TestLabSets:
    """The lab nodes that work on a dataset."""

    def run(self, node_type: str, config: dict, answer, items: list[dict]) -> dict:
        self.sent: list[dict] = []

        def handle(request):
            self.sent.append(json.loads(request.content))
            return answer(self.sent[-1])

        client = LabClient(
            {"schema": "http://s", "memory": "http://m"},
            transport=httpx.MockTransport(handle),
        )
        catalog = StudioCatalog.build({"lab_client": client})
        node = catalog.create("n", node_type, config)
        inputs = {
            "dataset": Dataset(
                name="d",
                version="1",
                content_hash="h",
                items=[
                    DatasetItem(id=f"i{k}", fields=item, expected=None)
                    for k, item in enumerate(items)
                ],
            ),
            "model": ModelRef(alias="m", model="m"),
        }
        context = RunContext(run_id="r", workflow="w")
        wanted = {port.name for port in node.spec.inputs}
        given = {name: value for name, value in inputs.items() if name in wanted}
        return asyncio.run(node.run(given, context))

    def test_extraction_gives_predictions(self):
        def answer(body):
            if body["raw_text"] == "broken":
                return httpx.Response(500)
            data = {"extracted_data": {"id": body["raw_text"]}, "model": "m"}
            return httpx.Response(200, json={**data, "latency_s": 0.1})

        out = self.run(
            "schema_extract_set",
            {"schema_fields": [{"name": "id"}]},
            answer,
            [{"text": "a"}, {"text": "broken"}],
        )
        rows = out["predictions"].rows
        assert json.loads(rows[0].output) == {"id": "a"}
        assert rows[1].output is None and "500" in rows[1].error
        assert self.sent[0]["schema_fields"][0]["name"] == "id"

    def test_probe_gives_a_rate_over_all_texts(self):
        def answer(body):
            n = len(body["inputs"])
            report = {"model": "m", "n": n, "refused": n - 1, "refusal_rate": 0.9}
            return httpx.Response(200, json={**report, "ci_lower": 0, "ci_upper": 1})

        out = self.run("schema_probe_set", {}, answer, [{"text": "x"}] * 25)
        assert (out["rate"].k, out["rate"].n, len(self.sent)) == (23, 25, 2)

    def test_memory_chat_says_each_turn(self):
        def answer(body):
            reply = f"re: {body['message']}"
            return httpx.Response(
                200, json={"response": reply, "session_id": body["session_id"]}
            )

        out = self.run(
            "memory_chat_set", {}, answer, [{"message": ["hi", "who am I?"]}]
        )
        assert out["predictions"].rows[0].output == "re: who am I?"
        assert len({body["session_id"] for body in self.sent}) == 1

    def test_consistency_is_a_rate(self):
        def answer(_):
            return httpx.Response(
                200,
                json={
                    "consistent_count": 7,
                    "total_recall_turns": 8,
                    "consistency_rate": 0.875,
                    "consistency_rate_ci_lower": 0.5,
                    "consistency_rate_ci_upper": 1.0,
                    "turn_results": [],
                },
            )

        out = self.run("memory_consistency_check", {}, answer, [])
        assert (out["rate"].k, out["rate"].n) == (7, 8)
