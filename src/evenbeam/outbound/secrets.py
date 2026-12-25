"""Encrypts what the database must not show: names, logs, comments, answers,
message addresses and signing keys."""

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from evenbeam.errors import ConflictError


class SecretBox:
    """The key is in a file next to the uploads, not in the database: a copy
    of the database alone does not show a secret."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._fernet: Fernet | None = None

    @classmethod
    def of(cls, uploads_dir: str | Path) -> "SecretBox":
        """The box of an installation."""
        return cls(Path(uploads_dir) / ".secrets" / "studio.key")

    def lock(self, value: str) -> str:
        return self._box().encrypt(value.encode("utf-8")).decode("ascii")

    def open(self, token: str) -> str:
        try:
            return self._box().decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            raise ConflictError(
                "a stored secret cannot be read (the key file changed); enter it again"
            ) from None

    def _box(self) -> Fernet:
        if self._fernet is None:
            self._fernet = Fernet(self._key())
        return self._fernet

    def _key(self) -> bytes:
        try:
            return self._path.read_bytes().strip()
        except FileNotFoundError:
            pass
        self._path.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        try:
            handle = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            # A worker made it at the same time.
            return self._path.read_bytes().strip()
        with os.fdopen(handle, "wb") as file:
            file.write(key)
        return key
