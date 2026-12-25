"""Change the description of a dataset, a prompt or a workflow. Its content
changes only with a new version."""

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database

from .models import Described, DescriptionChange
from .service import ArchiveService


class DescriptionService:
    def __init__(
        self, database: Database, policy: AccessPolicy, archive: ArchiveService
    ) -> None:
        self._database = database
        self._policy = policy
        self._archive = archive

    async def change(self, principal: Principal, body: DescriptionChange) -> Described:
        """Audit: <kind>.describe, with the text before and after."""
        async with self._database.session() as session, session.begin():
            row, project = await self._archive.open(session, principal, body)
            before, row.description = row.description, body.description
            if before != body.description:
                AuditLog.add(
                    session,
                    principal.user_id,
                    f"{body.kind.value}.describe",
                    f"{body.kind.value}:{project.slug}/{row.name}",
                    detail={"before": before, "after": body.description},
                    project_id=project.id,
                )
        return Described(**body.model_dump())
