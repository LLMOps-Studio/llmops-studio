from gate_setup import GateStudio

QUOTA = "/api/v1/projects/support/quota"
SET = "/api/v1/admin/projects/support/quota"


class TestQuota:
    def test_a_run_counts_its_model_requests_and_tokens(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            before = gates.users["viewer"].get(QUOTA).json()
            gates.gate(gates.version("good"))
            after = gates.users["viewer"].get(QUOTA).json()
        assert (before["requests_today"], before["tokens_today"]) == (0, 0)
        assert after["requests_today"] == gates.models.calls > 0
        # The fake model reports 20 + 8 tokens for each call.
        assert after["tokens_today"] == 28 * after["requests_today"]
        assert after["requests_per_day"] is None

    def test_a_project_over_its_limit_gets_429_and_an_audit_entry(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            number = gates.version("good")
            gates.gate(number)
            response = gates.admin.put(SET, json={"requests_per_day": 1})
            refused = gates.admin.post(
                f"/api/v1/teams/support/agents/triage/versions/{number}/gates",
                json={"suite": "tickets", "force": True},
            )
            audit = gates.admin.get("/api/v1/audit?action=quota.exceeded").json()
        assert response.status_code == 200
        assert response.json()["requests_per_day"] == 1
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "quota_exceeded"
        assert any(entry["action"] == "quota.exceeded" for entry in audit)

    def test_no_limit_after_the_limit_is_removed(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            number = gates.version("good")
            gates.admin.put(SET, json={"requests_per_day": 0})
            gates.admin.put(SET, json={"requests_per_day": None})
            gate = gates.gate(number)
        assert gate["verdict"] == "PASS"

    def test_only_an_admin_sets_a_limit(self, tmp_path):
        with GateStudio.open(tmp_path) as gates:
            refused = gates.users["lead"].put(SET, json={"tokens_per_day": 10})
        assert refused.status_code == 403
