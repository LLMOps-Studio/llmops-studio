"""Columns that are encrypted in the database: names of people, the texts of
the audit log, comments, and the questions and answers of runs.

The key is in a file, not in the database, so a copy of the database alone
shows none of it.
"""

import json
from typing import Any, ClassVar, Protocol

from sqlalchemy import JSON, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class Box(Protocol):
    """Locks and opens a text with the key of this installation."""

    def lock(self, value: str) -> str: ...

    def open(self, token: str) -> str: ...


class Seal:
    """The box of one database. It is on the dialect of the engine, because a
    column type gets nothing else of the connection."""

    MARK: ClassVar[str] = "enc1:"
    UNREADABLE: ClassVar[str] = "[unreadable: the key file changed]"

    @staticmethod
    def attach(dialect: Dialect, box: Box | None) -> None:
        dialect.evenbeam_box = box

    @classmethod
    def lock(cls, dialect: Dialect, text: str) -> str:
        box: Box | None = getattr(dialect, "evenbeam_box", None)
        return text if box is None else cls.MARK + box.lock(text)

    @classmethod
    def open(cls, dialect: Dialect, stored: str) -> str | None:
        """None: the key is gone or another one."""
        box: Box | None = getattr(dialect, "evenbeam_box", None)
        if box is None:
            return None
        try:
            return box.open(stored.removeprefix(cls.MARK))
        except Exception:  # noqa: BLE001 - one lost text must not close a page
            return None

    @classmethod
    def is_sealed(cls, stored: Any) -> bool:
        return isinstance(stored, str) and stored.startswith(cls.MARK)


class SealedText(TypeDecorator[str]):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        return None if value is None else Seal.lock(dialect, value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        if not Seal.is_sealed(value):
            return value  # a row of an earlier release
        opened = Seal.open(dialect, value)
        return Seal.UNREADABLE if opened is None else opened


class SealedJson(TypeDecorator[Any]):
    """The column holds one JSON string: the encrypted document."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        text = json.dumps(value, ensure_ascii=False)
        sealed = Seal.lock(dialect, text)
        return sealed if Seal.is_sealed(sealed) else value

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if not Seal.is_sealed(value):
            return value
        opened = Seal.open(dialect, value)
        return {"unreadable": Seal.UNREADABLE} if opened is None else json.loads(opened)
