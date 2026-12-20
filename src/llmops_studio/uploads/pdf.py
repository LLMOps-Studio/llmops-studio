"""Active content and compressed data in a PDF, read from its bytes."""

import re
import zlib
from typing import ClassVar

from llmops_studio.errors import UnsafeFileError


class PdfInspector:
    """Refuses a PDF with active content or too much compressed data.

    A corpus PDF gives text to the RAG lab; it needs no scripts, actions or
    attached files. The inspector reads the bytes and does not run a PDF
    parser:

    - Names: ``/JavaScript``, ``/JS``, ``/OpenAction``, ``/AA``,
      ``/Launch``, ``/EmbeddedFile`` and ``/EmbeddedFiles``, also when a
      name hides letters as ``#xx`` (``/Java#53cript``).
    - Streams: a PDF keeps its pages in compressed streams, like an
      archive keeps its files. The inspector inflates each Flate stream,
      with limits on the number of streams, the inflated size and the
      ratio, and looks for the names in the inflated data too (object
      streams hold dictionaries).

    These are light checks (Faz S0). A stream with another filter, or a
    PDF that a parser reads differently, is for the scanner of Faz S1.
    """

    ACTIVE: ClassVar[dict[bytes, str]] = {
        b"JavaScript": "JavaScript",
        b"JS": "JavaScript",
        b"OpenAction": "an action that runs when the file opens",
        b"AA": "automatic actions",
        b"Launch": "an action that starts a program",
        b"EmbeddedFile": "an embedded file",
        b"EmbeddedFiles": "an embedded file",
    }
    MAX_STREAMS: ClassVar[int] = 10_000
    MAX_INFLATED_BYTES: ClassVar[int] = 64 * 1024 * 1024
    # A stream that inflates past this size must not grow more than
    # MAX_RATIO times (text and fonts grow 2 to 10 times).
    RATIO_FLOOR_BYTES: ClassVar[int] = 10 * 1024 * 1024
    MAX_RATIO: ClassVar[int] = 100

    NAME: ClassVar[re.Pattern[bytes]] = re.compile(rb"/([^\s/<>\[\]()%{}]+)")
    ESCAPE: ClassVar[re.Pattern[bytes]] = re.compile(rb"#([0-9A-Fa-f]{2})")
    STREAM: ClassVar[re.Pattern[bytes]] = re.compile(
        rb"stream\r?\n(.*?)endstream", re.DOTALL
    )

    def check(self, content: bytes) -> None:
        self.names(content)
        streams = self.STREAM.findall(content)
        if len(streams) > self.MAX_STREAMS:
            raise UnsafeFileError(
                f"the PDF has {len(streams)} streams; the limit is {self.MAX_STREAMS}"
            )
        inflated_total = 0
        for stream in streams:
            inflated = self.inflate(stream, self.MAX_INFLATED_BYTES - inflated_total)
            if inflated is None:
                continue
            inflated_total += len(inflated)
            if inflated_total > self.MAX_INFLATED_BYTES:
                raise UnsafeFileError(
                    "the PDF inflates to more than "
                    f"{self.MAX_INFLATED_BYTES // (1024 * 1024)} MB"
                )
            if len(inflated) > self.RATIO_FLOOR_BYTES and len(
                inflated
            ) > self.MAX_RATIO * len(stream):
                raise UnsafeFileError(
                    f"a stream of the PDF inflates {len(inflated) // len(stream)} "
                    f"times; the limit is {self.MAX_RATIO}"
                )
            self.names(inflated)

    def names(self, data: bytes) -> None:
        """Refuses the data when it has a name of active content."""
        for match in self.NAME.finditer(data):
            name = self.ESCAPE.sub(self.unescape, match.group(1))
            if name in self.ACTIVE:
                raise UnsafeFileError(
                    f"the PDF has {self.ACTIVE[name]} (/{name.decode('latin-1')}); "
                    "studio-core does not store a PDF with active content"
                )

    @staticmethod
    def unescape(match: re.Match[bytes]) -> bytes:
        return bytes([int(match.group(1), 16)])

    @staticmethod
    def inflate(stream: bytes, limit: int) -> bytes | None:
        """The inflated stream, cut after ``limit + 1`` bytes; None when it
        is not Flate data."""
        try:
            return zlib.decompressobj().decompress(stream, max(limit, 0) + 1)
        except zlib.error:
            return None
