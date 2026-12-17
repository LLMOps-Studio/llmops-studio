import json

import pytest
from gate_setup import GateStudio

from llmops_studio.assets import AssetKind, UploadRules, UploadStorage
from llmops_studio.errors import InvalidInputError

ASSETS = "/api/v1/assets"


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class Jsonl:
    @staticmethod
    def of(rows: list[dict]) -> bytes:
        return ("\n".join(json.dumps(row) for row in rows) + "\n").encode()

    @staticmethod
    def tickets(count: int = 3, label: str = "refund") -> bytes:
        return Jsonl.of(
            [
                {"id": f"u{i}", "text": f"ticket {i}", "label": label}
                for i in range(count)
            ]
        )


class TestUploadRules:
    rules = UploadRules()

    def test_good_jsonl_gives_rows_and_common_fields(self):
        content = Jsonl.of([{"a": 1, "b": 2}, {"a": 3}]) + b"\n\n"

        checked = self.rules.check(AssetKind.DATASET, "set.jsonl", content)

        assert checked.rows == 2
        assert checked.fields == ["a"]

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            (b'{"a": 1}\n{"a": \n', "line 2 is not valid JSON"),
            (b'{"a": 1}\n[1, 2]\n', "row 2 is not a JSON object"),
            (b"\xff\xfe", "not UTF-8"),
            (b"", "empty"),
        ],
    )
    def test_bad_jsonl_names_the_problem(self, content, message):
        with pytest.raises(InvalidInputError, match=message):
            self.rules.check(AssetKind.DATASET, "set.jsonl", content)

    def test_required_fields_name_the_row(self):
        content = Jsonl.of([{"text": "a", "label": "x"}, {"text": "b"}])

        with pytest.raises(InvalidInputError, match="row 2 has no field label"):
            self.rules.check(AssetKind.DATASET, "s.jsonl", content, ["text", "label"])

    def test_size_and_row_limits(self, monkeypatch):
        monkeypatch.setattr(UploadRules, "MAX_ROWS", 2)
        with pytest.raises(InvalidInputError, match="3 rows; the limit is 2"):
            self.rules.check(AssetKind.DATASET, "s.jsonl", Jsonl.tickets(3))
        monkeypatch.setattr(UploadRules, "MAX_BYTES", 10)
        with pytest.raises(InvalidInputError, match="limit is 10"):
            self.rules.check(AssetKind.CORPUS, "doc.txt", b"x" * 11)

    def test_kind_decides_the_file_types(self):
        with pytest.raises(InvalidInputError, match="a dataset must be a .jsonl"):
            self.rules.check(AssetKind.DATASET, "doc.pdf", b"%PDF-1.7")
        with pytest.raises(InvalidInputError, match="not a PDF"):
            self.rules.check(AssetKind.CORPUS, "doc.pdf", b"hello")
        checked = self.rules.check(AssetKind.CORPUS, "DOC.PDF", b"%PDF-1.7 ...")
        assert checked.rows is None and checked.fields == []


class TestUploadStorage:
    def test_same_content_is_one_file(self, tmp_path):
        storage = UploadStorage(tmp_path)
        from llmops_studio.assets import MediaType

        first = storage.put(b"abc", MediaType.TXT)
        second = storage.put(b"abc", MediaType.TXT)

        assert first == second == UploadStorage.sha256(b"abc")
        assert [path.name for path in tmp_path.iterdir()] == [f"{first}.txt"]

    def test_a_path_is_only_a_sha256(self, tmp_path):
        from llmops_studio.assets import MediaType
        from llmops_studio.errors import NotFoundError

        with pytest.raises(NotFoundError):
            UploadStorage(tmp_path).path("../studio", MediaType.JSONL)


class TestAssetApi:
    def upload(self, client, name="golden", content=None, suite=None, kind="dataset"):
        data = {"kind": kind, "name": name}
        if suite:
            data["suite"] = suite
        filename = "set.jsonl" if kind == "dataset" else "doc.txt"
        return client.post(
            ASSETS,
            params={"project": "support"},
            data=data,
            files={"file": (filename, content or Jsonl.tickets())},
        )

    def test_upload_gives_version_1(self, gates):
        response = self.upload(gates.admin, suite="tickets")

        assert response.status_code == 201, response.text
        asset = response.json()
        assert asset["latest"]["number"] == 1
        assert asset["latest"]["rows"] == 3
        assert asset["latest"]["fields"] == ["id", "text", "label"]
        assert asset["project"] == "support"
        listed = gates.users["viewer"].get(ASSETS, params={"kind": "dataset"}).json()
        assert [item["name"] for item in listed] == ["golden"]

    def test_upload_without_suite_fields_is_refused(self, gates):
        content = Jsonl.of([{"text": "no label"}])

        response = self.upload(gates.admin, content=content, suite="tickets")

        assert response.status_code == 422
        assert "row 1 has no field label" in response.json()["error"]["message"]

    def test_same_name_twice_conflicts(self, gates):
        self.upload(gates.admin)
        assert self.upload(gates.admin).status_code == 409

    def test_edited_rows_are_a_new_version_and_the_old_one_stays(self, gates):
        asset = self.upload(gates.admin).json()
        rows_path = f"{ASSETS}/{asset['id']}/versions/1/rows"
        rows = gates.admin.get(rows_path).json()["rows"]
        rows[0]["label"] = "no_refund"
        del rows[2]

        response = gates.admin.post(
            f"{ASSETS}/{asset['id']}/rows",
            json={"rows": rows, "note": "fixed u0", "suite": "tickets"},
        )

        assert response.status_code == 201, response.text
        version = response.json()
        assert version["created"] is True
        assert version["number"] == 2 and version["rows"] == 2
        assert version["note"] == "fixed u0"
        assert version["sha256"] != asset["latest"]["sha256"]
        old = gates.admin.get(rows_path).json()
        assert old["total"] == 3 and old["rows"][0]["label"] == "refund"

    def test_appended_rows_follow_the_latest_rows(self, gates):
        asset = self.upload(gates.admin).json()
        bad_turn = {
            "id": "m1",
            "text": "Where is my order?",
            "label": "refund",
            "turn": 3,
        }

        response = gates.admin.post(
            f"{ASSETS}/{asset['id']}/rows:append",
            json={"rows": [bad_turn], "note": "memory chat turn 3"},
        )

        assert response.status_code == 201, response.text
        version = response.json()
        assert version["number"] == 2 and version["rows"] == 4
        assert version["note"] == "memory chat turn 3"
        rows = gates.admin.get(f"{ASSETS}/{asset['id']}/versions/2/rows").json()["rows"]
        assert rows[0]["id"] == "u0" and rows[-1] == bad_turn

    def test_appended_row_needs_the_dataset_fields(self, gates):
        asset = self.upload(gates.admin).json()

        response = gates.admin.post(
            f"{ASSETS}/{asset['id']}/rows:append", json={"rows": [{"text": "no id"}]}
        )

        assert response.status_code == 422
        assert "row 1 has no field id, label" in response.json()["error"]["message"]

    def test_viewer_cannot_append(self, gates):
        asset = self.upload(gates.admin).json()

        response = gates.users["viewer"].post(
            f"{ASSETS}/{asset['id']}/rows:append",
            json={"rows": [{"id": "x", "text": "t", "label": "refund"}]},
        )

        assert response.status_code == 403

    def test_same_content_adds_no_version(self, gates):
        asset = self.upload(gates.admin).json()

        response = gates.admin.post(
            f"{ASSETS}/{asset['id']}/versions",
            files={"file": ("again.jsonl", Jsonl.tickets())},
        )

        assert response.json()["created"] is False
        assert response.json()["number"] == 1

    def test_corpus_has_no_rows(self, gates):
        asset = self.upload(
            gates.admin, kind="corpus", content=b"Refund policy."
        ).json()

        assert asset["kind"] == "corpus" and asset["latest"]["media_type"] == "txt"
        response = gates.admin.get(f"{ASSETS}/{asset['id']}/versions/1/rows")
        assert response.status_code == 422

    def test_file_of_a_version(self, gates):
        asset = self.upload(
            gates.admin, kind="corpus", content=b"Refund policy."
        ).json()

        response = gates.users["viewer"].get(f"{ASSETS}/{asset['id']}/versions/1/file")

        assert response.status_code == 200
        assert response.content == b"Refund policy."
        assert response.headers["content-type"].startswith("text/plain")
        assert "golden-v1.txt" in response.headers["content-disposition"]

    def test_viewer_cannot_upload_but_engineer_can(self, gates):
        assert self.upload(gates.users["viewer"]).status_code == 403
        engineer = gates.add_user("eng", "engineer")
        assert self.upload(engineer, name="eng-set").status_code == 201
