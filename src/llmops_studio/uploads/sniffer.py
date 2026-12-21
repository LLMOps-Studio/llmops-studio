"""The kind of a file from its first bytes, not from its name."""

from typing import ClassVar


class ContentSniffer:
    """Finds binary file kinds by their magic bytes.

    A dataset, a corpus text and a trace file are UTF-8 text, and a corpus
    PDF starts with ``%PDF-``. A file that starts like an archive, a
    program or a pickle is none of these, whatever its name.
    """

    SIGNATURES: ClassVar[tuple[tuple[bytes, str], ...]] = (
        (b"PK\x03\x04", "a ZIP archive"),
        (b"PK\x05\x06", "a ZIP archive"),
        (b"\x1f\x8b", "a gzip archive"),
        (b"\xfd7zXZ\x00", "an xz archive"),
        (b"7z\xbc\xaf\x27\x1c", "a 7z archive"),
        (b"Rar!\x1a\x07", "a RAR archive"),
        (b"\x28\xb5\x2f\xfd", "a zstd archive"),
        (b"\x7fELF", "a Linux program"),
        (b"\xca\xfe\xba\xbe", "a Java class or macOS program"),
        (b"\xcf\xfa\xed\xfe", "a macOS program"),
    )
    # "BZh" and "MZ" can start a line of text too: these kinds need more.
    BZIP2_BLOCK: ClassVar[bytes] = b"1AY&SY"
    PE_HEADER_BYTES: ClassVar[int] = 64
    # A tar file has "ustar" at byte 257.
    TAR_OFFSET: ClassVar[int] = 257
    TAR_MAGIC: ClassVar[bytes] = b"ustar"
    # Pickle protocols 2 to 5 start with the PROTO opcode and the protocol.
    PICKLE_PROTO: ClassVar[int] = 0x80
    PICKLE_VERSIONS: ClassVar[range] = range(2, 6)

    def binary_kind(self, content: bytes) -> str | None:
        """What the file is when its first bytes are a known binary kind."""
        for magic, kind in self.SIGNATURES:
            if content.startswith(magic):
                return kind
        # bzip2: "BZh", the block size 1-9, then the block magic.
        if content[:3] == b"BZh" and content[4:10] == self.BZIP2_BLOCK:
            return "a bzip2 archive"
        # A Windows program: "MZ" and a binary DOS header.
        if content[:2] == b"MZ" and b"\x00" in content[: self.PE_HEADER_BYTES]:
            return "a Windows program"
        tar = content[self.TAR_OFFSET : self.TAR_OFFSET + len(self.TAR_MAGIC)]
        if tar == self.TAR_MAGIC:
            return "a tar archive"
        if self.is_pickle(content):
            return "a Python pickle"
        return None

    def is_pickle(self, content: bytes) -> bool:
        return (
            len(content) > 1
            and content[0] == self.PICKLE_PROTO
            and content[1] in self.PICKLE_VERSIONS
        )
