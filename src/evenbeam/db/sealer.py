"""Encrypts the rows of an earlier release, once."""

import logging
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import Text, cast, select, update
from sqlalchemy.orm import InstrumentedAttribute

from .database import Database
from .sealed import Seal
from .tables import (
    AppSettingRow,
    AuditRow,
    CandidateRow,
    NodeRunRow,
    NoteRow,
    RunAnswerRow,
    RunRow,
    UserRow,
)

logger = logging.getLogger(__name__)


class Sealer:
    COLUMNS: ClassVar[list[InstrumentedAttribute[Any]]] = [
        UserRow.display_name,
        AuditRow.reason,
        AuditRow.detail,
        NoteRow.body,
        RunRow.error,
        NodeRunRow.outputs,
        NodeRunRow.error_message,
        RunAnswerRow.row,
        CandidateRow.fields,
    ]
    NAME: ClassVar[str] = "sealed_columns"
    BATCH: ClassVar[int] = 200

    def __init__(self, database: Database) -> None:
        self._database = database

    async def run(self) -> int:
        """Safe next to running workers: a row that changed in between is
        sealed already, and the update leaves it."""
        names = [str(column) for column in self.COLUMNS]
        async with self._database.session() as session:
            done = await session.get(AppSettingRow, self.NAME)
            known = set(done.value["columns"]) if done else set()
        count = 0
        for column, name in zip(self.COLUMNS, names, strict=True):
            if name not in known:
                count += await self._column(column)
        if set(names) - known:
            async with self._database.session() as session, session.begin():
                row = await session.get(AppSettingRow, self.NAME)
                if row is None:
                    row = AppSettingRow(name=self.NAME)
                    session.add(row)
                row.value = {"columns": names}
                row.updated_at = datetime.now(UTC)
        if count:
            logger.info("encrypted %d value(s) of an earlier release", count)
        return count

    async def _column(self, column: InstrumentedAttribute[Any]) -> int:
        key = column.class_.id
        plain = cast(column, Text).not_like(f"%{Seal.MARK}%")
        count, last = 0, None
        while True:
            query = select(key, column).where(column.is_not(None), plain)
            if last is not None:
                query = query.where(key > last)
            async with self._database.session() as session, session.begin():
                rows = (
                    (await session.execute(query.order_by(key).limit(self.BATCH)))
                    .tuples()
                    .all()
                )
                for row_id, value in rows:
                    if value is not None:
                        await session.execute(
                            update(column.class_)
                            .where(key == row_id, plain)
                            .values({column: value})
                            .execution_options(synchronize_session=False)
                        )
                        count += 1
            if len(rows) < self.BATCH:
                return count
            last = rows[-1][0]
