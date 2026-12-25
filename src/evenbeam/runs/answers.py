"""The answers of runs that did not succeed yet, one database row each."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.db import Database
from evenbeam.db.tables import NodeRunRow, RunAnswerRow, RunRow
from evenbeam.engine import AnswerLog

from .models import NodeRunRecord


class AnswerStore(AnswerLog):
    # Answers of a run that nobody continued in this time go away.
    KEEP = timedelta(days=30)

    def __init__(self, database: Database) -> None:
        self._database = database

    async def begin(
        self, run_id: str, node_id: str, total: int
    ) -> dict[tuple[str, int], dict[str, Any]]:
        now = datetime.now(UTC)
        async with self._database.session() as session, session.begin():
            await session.execute(
                update(NodeRunRow)
                .where(NodeRunRow.run_id == run_id, NodeRunRow.node_id == node_id)
                .values(total=total)
            )
            # A run that was paused has its own answers.
            own = (
                await session.scalars(
                    select(RunAnswerRow).where(
                        RunAnswerRow.run_id == run_id, RunAnswerRow.node_id == node_id
                    )
                )
            ).all()
            if own:
                return {(row.item_id, row.rerun): row.row for row in own}
            earlier = await session.scalar(
                select(RunRow.continue_from).where(RunRow.id == run_id)
            )
            if earlier is None:
                return {}
            rows = (
                await session.scalars(
                    select(RunAnswerRow).where(
                        RunAnswerRow.run_id == earlier, RunAnswerRow.node_id == node_id
                    )
                )
            ).all()
            # The new run has them too, so it can be continued again.
            session.add_all(
                RunAnswerRow(
                    run_id=run_id,
                    node_id=node_id,
                    item_id=row.item_id,
                    rerun=row.rerun,
                    row=row.row,
                    at=now,
                )
                for row in rows
            )
            return {(row.item_id, row.rerun): row.row for row in rows}

    async def add(
        self, run_id: str, node_id: str, item_id: str, rerun: int, row: dict[str, Any]
    ) -> None:
        async with self._database.session() as session, session.begin():
            dialect = session.get_bind().dialect.name
            insert = (postgresql if dialect == "postgresql" else sqlite).insert
            # After a quick pause and resume, the answer that was on its way
            # can come twice: the first one stays.
            await session.execute(
                insert(RunAnswerRow)
                .values(
                    run_id=run_id,
                    node_id=node_id,
                    item_id=item_id,
                    rerun=rerun,
                    row=row,
                    at=datetime.now(UTC),
                )
                .on_conflict_do_nothing()
            )

    @staticmethod
    async def progress(
        session: AsyncSession, run_id: str, nodes: list[NodeRunRecord]
    ) -> None:
        """Fill the counts of the nodes that ask for answers."""
        rows = await session.execute(
            select(RunAnswerRow.node_id, func.count(), func.max(RunAnswerRow.at))
            .where(RunAnswerRow.run_id == run_id)
            .group_by(RunAnswerRow.node_id)
        )
        found = {node_id: (count, last) for node_id, count, last in rows.tuples()}
        for node in nodes:
            if node.total is not None:
                node.answered, last = found.get(node.node_id, (0, None))
                node.last_answer_at = last

    @staticmethod
    async def kept(session: AsyncSession, run_id: str | None) -> bool:
        """True when a later run can continue with the answers of this one."""
        if run_id is None:
            return False
        found = await session.scalar(
            select(RunAnswerRow.id).where(RunAnswerRow.run_id == run_id).limit(1)
        )
        return found is not None

    @staticmethod
    async def forget(session: AsyncSession, run_id: str) -> None:
        """A run that succeeded has its answers in its outputs."""
        await session.execute(delete(RunAnswerRow).where(RunAnswerRow.run_id == run_id))

    async def prune(self) -> None:
        async with self._database.session() as session, session.begin():
            await session.execute(
                delete(RunAnswerRow).where(
                    RunAnswerRow.at < datetime.now(UTC) - self.KEEP
                )
            )
