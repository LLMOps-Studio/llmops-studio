import gzip
import io
import json
import pickle
import tarfile
import zipfile
import zlib

import pytest
from gate_setup import GateStudio

from llmops_studio.assets.models import MediaType
from llmops_studio.errors import UnsafeFileError
from llmops_studio.uploads import ContentSniffer, PdfInspector, UploadGuard

ASSETS = "/api/v1/assets"
IMPORTS = "/api/v1/imports"
SUPPORT = {"project": "support"}


@pytest.fixture
def gates(tmp_path):
    with GateStudio.open(tmp_path) as setup:
        yield setup


class Files:
    """Small files of each kind that the guard must know."""

    TEXT = b'{"id": "u1", "text": "ticket", "label": "refund"}\n'

    @classmethod
    def zip(cls) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("set.jsonl", cls.TEXT)
        return buffer.getvalue()

    @classmethod
    def tar(cls) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            info = tarfile.TarInfo("set.jsonl")
            info.size = len(cls.TEXT)
            archive.addfile(info, io.BytesIO(cls.TEXT))
        return buffer.getvalue()

    @classmethod
    def gzip(cls) -> bytes:
        return gzip.compress(cls.TEXT)

    @staticmethod
    def pickle() -> bytes:
        return pickle.dumps({"id": "u1"}, protocol=4)


class PdfFiles:
    """PDF bytes with the parts that the inspector reads."""

    @staticmethod
    def of(*objects: bytes) -> bytes:
        body = b"".join(
            b"%d 0 obj\n" % number + item + b"\nendobj\n"
            for number, item in enumerate(objects, start=1)
        )
        return b"%PDF-1.7\n" + body + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"

    @staticmethod
    def stream(data: bytes, compress: bool = True) -> bytes:
        payload = zlib.compress(data) if compress else data
        head = b"<< /Length %d" % len(payload)
        head += b" /Filter /FlateDecode >>" if compress else b" >>"
        return head + b"\nstream\n" + payload + b"\nendstream"

    @classmethod
    def clean(cls) -> bytes:
        return cls.of(
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
            cls.stream(b"BT /F1 12 Tf 72 712 Td (Leave: 20 days a year.) Tj ET"),
        )

    @classmethod
    def with_catalog(cls, entry: bytes) -> bytes:
        return cls.of(b"<< /Type /Catalog /Pages 2 0 R " + entry + b" >>")


class TestContentSniffer:
    sniffer = ContentSniffer()

    @pytest.mark.parametrize(
        ("content", "kind"),
        [
            (Files.zip(), "a ZIP archive"),
            (Files.tar(), "a tar archive"),
            (Files.gzip(), "a gzip archive"),
            (Files.pickle(), "a Python pickle"),
            (b"\x7fELF\x02\x01\x01\x00", "a Linux program"),
            (b"MZ\x90\x00\x03\x00\x00\x00", "a Windows program"),
            (b"BZh91AY&SY\x00\x00", "a bzip2 archive"),
        ],
    )
    def test_binary_kinds_are_found_by_their_first_bytes(self, content, kind):
        assert self.sniffer.binary_kind(content) == kind

    @pytest.mark.parametrize(
        "content",
        [Files.TEXT, b"MZ is a postcode prefix.\n", b"BZh is a short word.\n"],
    )
    def test_text_is_no_binary_kind(self, content):
        assert self.sniffer.binary_kind(content) is None


class TestPdfInspector:
    inspector = PdfInspector()

    def test_a_plain_pdf_passes(self):
        self.inspector.check(PdfFiles.clean())

    @pytest.mark.parametrize(
        ("entry", "message"),
        [
            (b"/OpenAction << /S /JavaScript /JS (app.alert(1)) >>", "/OpenAction"),
            (b"/Names << /JavaScript 5 0 R >>", "JavaScript"),
            (b"/AA << /O 6 0 R >>", "automatic actions"),
            (b"/OpenAction << /S /Launch /F (calc.exe) >>", "/OpenAction"),
            (b"/Names << /EmbeddedFiles 7 0 R >>", "an embedded file"),
            # A name may hide letters as #xx.
            (b"/Names << /Java#53cript 5 0 R >>", "/JavaScript"),
        ],
    )
    def test_active_content_is_refused(self, entry, message):
        with pytest.raises(UnsafeFileError, match=message):
            self.inspector.check(PdfFiles.with_catalog(entry))

    def test_active_content_in_a_compressed_object_stream_is_refused(self):
        hidden = PdfFiles.stream(b"5 0 << /S /JavaScript /JS (app.alert(1)) >>")
        content = PdfFiles.of(b"<< /Type /ObjStm /N 1 /First 4 >>", hidden)

        with pytest.raises(UnsafeFileError, match="JavaScript"):
            self.inspector.check(content)

    def test_a_stream_that_inflates_too_many_times_is_refused(self):
        content = PdfFiles.of(PdfFiles.stream(b"\x00" * (20 * 1024 * 1024)))

        with pytest.raises(UnsafeFileError, match="inflates .* times"):
            self.inspector.check(content)

    def test_a_pdf_that_inflates_past_the_total_limit_is_refused(self):
        part = PdfFiles.stream(b"\x00" * (9 * 1024 * 1024))
        content = PdfFiles.of(*[part] * 8)

        with pytest.raises(UnsafeFileError, match="more than 64 MB"):
            self.inspector.check(content)

    def test_too_many_streams_are_refused(self):
        part = PdfFiles.stream(b"x", compress=False)
        content = PdfFiles.of(*[part] * (PdfInspector.MAX_STREAMS + 1))

        with pytest.raises(UnsafeFileError, match="streams"):
            self.inspector.check(content)


class TestUploadGuard:
    guard = UploadGuard()

    @pytest.mark.parametrize("media_type", [MediaType.JSONL, MediaType.TXT])
    def test_a_zip_with_a_text_name_is_refused(self, media_type):
        with pytest.raises(UnsafeFileError, match="ZIP archive"):
            self.guard.check(Files.zip(), media_type)

    def test_text_with_nul_bytes_is_refused(self):
        with pytest.raises(UnsafeFileError, match="NUL bytes"):
            self.guard.check(b"text\x00more", MediaType.TXT)

    def test_text_passes(self):
        self.guard.check(Files.TEXT, MediaType.JSONL)


class TestRefusedUploads:
    @staticmethod
    def upload(client, kind: str, filename: str, content: bytes, name: str = "doc"):
        return client.post(
            ASSETS,
            params=SUPPORT,
            data={"kind": kind, "name": name},
            files={"file": (filename, content)},
        )

    @staticmethod
    def rejected(client) -> list[dict]:
        return client.get("/api/v1/audit?action=upload.rejected").json()

    def test_a_pdf_with_javascript_is_refused_and_audited(self, gates):
        content = PdfFiles.with_catalog(b"/Names << /JavaScript 5 0 R >>")

        response = self.upload(gates.admin, "corpus", "policy.pdf", content)

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "unsafe_file"
        [entry] = self.rejected(gates.admin)
        assert entry["target"] == "corpus:doc"
        assert entry["detail"]["filename"] == "policy.pdf"
        assert "JavaScript" in entry["reason"]
        assets = gates.admin.get(ASSETS, params={**SUPPORT, "kind": "corpus"}).json()
        assert assets == []

    def test_a_zip_named_jsonl_is_refused_also_as_a_new_version(self, gates):
        first = self.upload(
            gates.admin, "dataset", "set.jsonl", Files.TEXT, name="golden"
        )
        assert first.status_code == 201, first.text

        response = gates.admin.post(
            f"{ASSETS}/{first.json()['id']}/versions",
            files={"file": ("set.jsonl", Files.zip())},
        )

        assert response.status_code == 422
        assert "ZIP archive" in response.json()["error"]["message"]
        assert [e["target"] for e in self.rejected(gates.admin)] == ["dataset:golden"]

    def test_a_pickle_trace_file_is_refused_and_audited(self, gates):
        response = gates.admin.post(
            IMPORTS,
            params=SUPPORT,
            data={"format": "jsonl"},
            files={"file": ("traces.jsonl", Files.pickle())},
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "unsafe_file"
        [entry] = self.rejected(gates.admin)
        assert entry["target"] == "import"

    def test_a_trace_file_over_the_limit_is_refused_while_it_is_read(self, gates):
        line = json.dumps({"input": "x" * 1000}).encode() + b"\n"
        content = line * (11 * 1024)

        response = gates.admin.post(
            IMPORTS,
            params=SUPPORT,
            data={"format": "jsonl"},
            files={"file": ("traces.jsonl", content)},
        )

        assert response.status_code == 422
        assert "over the limit" in response.json()["error"]["message"]

    def test_a_viewer_gets_403_and_no_audit_entry(self, gates):
        response = self.upload(
            gates.users["viewer"], "dataset", "set.jsonl", Files.zip()
        )

        assert response.status_code == 403
        assert self.rejected(gates.admin) == []
