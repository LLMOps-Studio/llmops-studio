"""The prompt store of a project: one place for the prompt lab, the
Prompts page and the version form."""

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.agents import RegistryService
from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AgentVersionRow,
    ProjectRow,
    PromptRow,
    PromptVersionRow,
    UserRow,
)
from evenbeam.errors import ConflictError, InvalidInputError, NotFoundError
from evenbeam.nodes.sources import PromptTemplateNode
from evenbeam.projects import ProjectScope

from .diff import TextDiff
from .models import (
    PromptCreate,
    PromptDetail,
    PromptDiff,
    PromptRecord,
    PromptText,
    PromptVersionCreated,
    PromptVersionRecord,
)


class PromptStore:
    """A prompt version is immutable: an edit is a new version. The same
    system and template text as an existing version adds nothing."""

    def __init__(self, database: Database, policy: AccessPolicy) -> None:
        self._database = database
        self._scope = ProjectScope(policy)

    async def all(
        self, principal: Principal, project: str | None = None
    ) -> list[PromptRecord]:
        """The prompts of ``project``; None or ``*``: of every project that
        the user sees."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.execute(
                select(PromptRow, ProjectRow.slug)
                .join(ProjectRow, ProjectRow.id == PromptRow.project_id)
                .where(PromptRow.project_id.in_(ids), PromptRow.archived_at.is_(None))
                .order_by(PromptRow.name)
            )
            return [
                await self._record(session, prompt, project)
                for prompt, project in rows.tuples()
            ]

    async def get(self, principal: Principal, prompt_id: int) -> PromptDetail:
        async with self._database.session() as session:
            prompt, project = await self._open(session, principal, prompt_id)
            record = await self._record(session, prompt, project)
            versions = await session.scalars(
                select(PromptVersionRow)
                .where(PromptVersionRow.prompt_id == prompt.id)
                .order_by(PromptVersionRow.number.desc())
            )
            used = await self._used_by(session, prompt)
            history = [
                await self._version_record(
                    session, row, used.get((str(row.number), row.content_hash), [])
                )
                for row in versions
            ]
            return PromptDetail(**record.model_dump(), history=history)

    async def diff(
        self, principal: Principal, prompt_id: int, base: int, head: int
    ) -> PromptDiff:
        async with self._database.session() as session:
            await self._open(session, principal, prompt_id)
            old = await self._version(session, prompt_id, base)
            new = await self._version(session, prompt_id, head)
        return PromptDiff(
            base=base,
            head=head,
            system=TextDiff.lines(old.system, new.system),
            template=TextDiff.lines(old.template, new.template),
        )

    async def create(
        self, principal: Principal, body: PromptCreate, project_slug: str | None = None
    ) -> PromptDetail:
        """A new prompt in ``project_slug`` (default: the personal project)."""
        self.variables(body.template)
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(
                session, principal, project_slug, "asset.write"
            )
            prompt = PromptRow(
                project_id=project.id,
                name=body.name,
                description=body.description,
                created_at=datetime.now(UTC),
            )
            session.add(prompt)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"a prompt named '{body.name}' exists") from None
            await self._add_version(session, principal, prompt, body)
            AuditLog.add(
                session,
                principal.user_id,
                "prompt.create",
                f"prompt:{body.name}",
                project_id=project.id,
            )
            prompt_id = prompt.id
        return await self.get(principal, prompt_id)

    async def add_version(
        self, principal: Principal, prompt_id: int, body: PromptText
    ) -> PromptVersionCreated:
        self.variables(body.template)
        content_hash = self.content_hash(body.system, body.template)
        async with self._database.session() as session, session.begin():
            prompt, _ = await self._open(session, principal, prompt_id, write=True)
            existing = await session.scalar(
                select(PromptVersionRow).where(
                    PromptVersionRow.prompt_id == prompt.id,
                    PromptVersionRow.content_hash == content_hash,
                )
            )
            if existing is not None:
                record = await self._version_record(session, existing, [])
                return PromptVersionCreated(created=False, **record.model_dump())
            row = await self._add_version(session, principal, prompt, body)
            AuditLog.add(
                session,
                principal.user_id,
                "prompt.version",
                f"prompt:{prompt.name}@{row.number}",
                reason=body.note,
                project_id=prompt.project_id,
            )
            record = await self._version_record(session, row, [])
            return PromptVersionCreated(created=True, **record.model_dump())

    @staticmethod
    def content_hash(system: str, template: str) -> str:
        text = json.dumps({"system": system, "template": template}, sort_keys=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def variables(template: str) -> list[str]:
        try:
            return PromptTemplateNode.variables(template)
        except ValueError as error:
            raise InvalidInputError(f"the template is not valid: {error}") from None

    async def _add_version(
        self,
        session: AsyncSession,
        principal: Principal,
        prompt: PromptRow,
        body: PromptText,
    ) -> PromptVersionRow:
        number = (
            await session.scalar(
                select(func.max(PromptVersionRow.number)).where(
                    PromptVersionRow.prompt_id == prompt.id
                )
            )
            or 0
        ) + 1
        row = PromptVersionRow(
            prompt_id=prompt.id,
            number=number,
            system=body.system,
            template=body.template,
            content_hash=self.content_hash(body.system, body.template),
            note=body.note,
            created_by=principal.user_id,
            created_at=datetime.now(UTC),
        )
        session.add(row)
        await session.flush()
        return row

    async def _record(
        self, session: AsyncSession, prompt: PromptRow, project: str
    ) -> PromptRecord:
        latest = await session.scalar(
            select(PromptVersionRow)
            .where(PromptVersionRow.prompt_id == prompt.id)
            .order_by(PromptVersionRow.number.desc())
            .limit(1)
        )
        if latest is None:
            raise NotFoundError(f"prompt '{prompt.name}' has no version")
        return PromptRecord(
            id=prompt.id,
            project=project,
            name=prompt.name,
            description=prompt.description,
            created_at=prompt.created_at,
            latest=await self._version_record(session, latest, []),
            versions=latest.number,
        )

    async def _version_record(
        self, session: AsyncSession, row: PromptVersionRow, used_by: list[str]
    ) -> PromptVersionRecord:
        author = await session.get(UserRow, row.created_by) if row.created_by else None
        return PromptVersionRecord(
            id=row.id,
            number=row.number,
            system=row.system,
            template=row.template,
            variables=self.variables(row.template),
            content_hash=row.content_hash,
            note=row.note,
            created_by=author.username if author else None,
            created_at=row.created_at,
            used_by=used_by,
        )

    async def _used_by(
        self, session: AsyncSession, saved: PromptRow
    ) -> dict[tuple[str, str], list[str]]:
        """(prompt version, content hash) -> agent versions of the same
        project with that prompt."""
        rows = await session.execute(
            select(ProjectRow.slug, AgentRow.slug, AgentVersionRow)
            .join(AgentRow, AgentRow.project_id == ProjectRow.id)
            .join(AgentVersionRow, AgentVersionRow.agent_id == AgentRow.id)
            .where(AgentRow.project_id == saved.project_id)
            .order_by(AgentVersionRow.created_at.desc())
        )
        used: dict[tuple[str, str], list[str]] = {}
        for project, agent, version in rows.tuples():
            prompt = version.spec.get("prompt") or {}
            if prompt.get("name") != saved.name:
                continue
            key = (
                str(prompt.get("version", "1")),
                self.content_hash(prompt.get("system", ""), prompt.get("template", "")),
            )
            used.setdefault(key, []).append(
                RegistryService.ref(project, agent, version.number)
            )
        return used

    @staticmethod
    async def _version(
        session: AsyncSession, prompt_id: int, number: int
    ) -> PromptVersionRow:
        version = await session.scalar(
            select(PromptVersionRow).where(
                PromptVersionRow.prompt_id == prompt_id,
                PromptVersionRow.number == number,
            )
        )
        if version is None:
            raise NotFoundError(f"prompt {prompt_id} has no version {number}")
        return version

    @staticmethod
    async def _find(session: AsyncSession, prompt_id: int) -> tuple[PromptRow, str]:
        row = await session.execute(
            select(PromptRow, ProjectRow.slug)
            .join(ProjectRow, ProjectRow.id == PromptRow.project_id)
            .where(PromptRow.id == prompt_id)
        )
        found = row.tuples().first()
        if found is None:
            raise NotFoundError(f"prompt {prompt_id} does not exist")
        return found

    async def _open(
        self,
        session: AsyncSession,
        principal: Principal,
        prompt_id: int,
        write: bool = False,
    ) -> tuple[PromptRow, str]:
        """The prompt and its project slug; 404 when the user does not see
        its project."""
        prompt, slug = await self._find(session, prompt_id)
        project = await session.get(ProjectRow, prompt.project_id)
        try:
            await self._scope.check(
                session,
                principal,
                project,
                "asset.write" if write else "asset.read",
                write,
            )
        except NotFoundError:
            raise NotFoundError(f"prompt {prompt_id} does not exist") from None
        if write:
            self._scope.check_open(f"prompt '{prompt.name}'", prompt.archived_at)
        return prompt, slug
