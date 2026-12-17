"""Content-addressed storage of uploaded files."""

import hashlib
import os
import tempfile
from pathlib import Path

from llmops_studio.errors import NotFoundError

from .models import MediaType


class UploadStorage:
    """One file per content: ``<root>/<sha256>.<media type>``.

    A file is written once and never changed, so a sha256 in a gate
    report always names the same bytes. The write goes to a temporary
    file first, so a reader never sees half a file.
    """

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)

    @staticmethod
    def sha256(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    def put(self, content: bytes, media_type: MediaType) -> str:
        sha = self.sha256(content)
        path = self.path(sha, media_type)
        if path.is_file():
            return sha
        self._root.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self._root, suffix=".part")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(content)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        return sha

    def read(self, sha: str, media_type: MediaType) -> bytes:
        path = self.path(sha, media_type)
        if not path.is_file():
            raise NotFoundError(f"the file {sha[:12]} is missing from the uploads")
        return path.read_bytes()

    def media_type(self, sha: str, choices: tuple[MediaType, ...]) -> MediaType:
        """The type of the stored file of ``sha``, one of ``choices``."""
        for choice in choices:
            if self.path(sha, choice).is_file():
                return choice
        raise NotFoundError(f"the file {sha[:12]} is missing from the uploads")

    def path(self, sha: str, media_type: MediaType) -> Path:
        if len(sha) != 64 or not all(char in "0123456789abcdef" for char in sha):
            raise NotFoundError(f"'{sha}' is not a sha256")
        return self._root / f"{sha}.{media_type.value}"
