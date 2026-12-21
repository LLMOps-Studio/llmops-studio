"""The content checks that every stored upload passes."""

from typing import ClassVar

from llmops_studio.assets.models import MediaType
from llmops_studio.errors import UnsafeFileError

from .pdf import PdfInspector
from .sniffer import ContentSniffer


class UploadGuard:
    """Refuses content that is not the kind of file that the upload names.

    A JSONL dataset, a text corpus and a trace file are UTF-8 text: binary
    kinds and NUL bytes are refused. A PDF corpus passes the PdfInspector.
    The other rules of a file (size, encoding, rows) are the caller's.
    """

    TEXT: ClassVar[frozenset[MediaType]] = frozenset(
        {MediaType.JSONL, MediaType.TXT, MediaType.JSON}
    )

    def __init__(
        self, sniffer: ContentSniffer | None = None, pdf: PdfInspector | None = None
    ) -> None:
        self._sniffer = sniffer or ContentSniffer()
        self._pdf = pdf or PdfInspector()

    def check(self, content: bytes, media_type: MediaType) -> None:
        kind = self._sniffer.binary_kind(content)
        if kind is not None:
            raise UnsafeFileError(
                f"the file is {kind}, not a {media_type.value} file; "
                "studio-core does not store archives, programs or pickles"
            )
        if media_type is MediaType.PDF:
            self._pdf.check(content)
        elif media_type in self.TEXT and b"\x00" in content:
            raise UnsafeFileError(
                f"the file has binary data (NUL bytes); a {media_type.value} file is text"
            )
