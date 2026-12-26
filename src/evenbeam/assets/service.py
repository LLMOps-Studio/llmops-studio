"""Datasets and corpora of a project, with immutable versions."""

from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AgentRow,
    AssetRow,
    AssetVersionRow,
    ProjectRow,
    UserRow,
)
from evenbeam.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnsafeFileError,
)
from evenbeam.gates import SuiteStore
from evenbeam.projects import ProjectScope
from evenbeam.uploads.audit import RejectedUploads

from .checks import UploadRules
from .models import (
    AppendRows,
    AssetDetail,
    AssetKind,
    AssetRecord,
    AssetRows,
    AssetVersionCreated,
    AssetVersionRecord,
    CheckedFile,
    MediaType,
    OfficialMark,
    RowsVersion,
)
from .storage import UploadStorage


class AssetService:
    HTTP_TYPES: ClassVar[dict[MediaType, str]] = {
        MediaType.JSONL: "application/jsonl",
        MediaType.PDF: "application/pdf",
        MediaType.TXT: "text/plain; charset=utf-8",
    }
    # Marking the official version of a golden set (G7).
    MARK_OFFICIAL: ClassVar[str] = "dataset.mark_official"
    """Every change of content is a new version; a version never changes.

    The same content as an existing version of the asset adds nothing and
    returns that version, so an upload can be repeated safely.
    """

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        storage: UploadStorage,
        suites: SuiteStore,
        rules: UploadRules | None = None,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._storage = storage
        self._suites = suites
        self._rules = rules or UploadRules()

    async def all(
        self,
        principal: Principal,
        kind: AssetKind | None = None,
        project: str | None = None,
    ) -> list[AssetRecord]:
        """The assets of ``project``; None or ``*``: of every project that
        the user sees."""
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            query = (
                select(AssetRow, ProjectRow.slug)
                .join(ProjectRow, ProjectRow.id == AssetRow.project_id)
                .where(AssetRow.project_id.in_(ids), AssetRow.archived_at.is_(None))
            )
            if kind is not None:
                query = query.where(AssetRow.kind == kind.value)
            rows = await session.execute(query.order_by(AssetRow.kind, AssetRow.name))
            return [
                await self._record(session, asset, project)
                for asset, project in rows.tuples()
            ]

    async def get(self, principal: Principal, asset_id: int) -> AssetDetail:
        async with self._database.session() as session:
            asset, project = await self._open(session, principal, asset_id)
            record = await self._record(session, asset, project)
            versions = await session.scalars(
                select(AssetVersionRow)
                .where(AssetVersionRow.asset_id == asset.id)
                .order_by(AssetVersionRow.number.desc())
            )
            used = await self._used_by(session)
            history = [
                await self._version_record(session, row, used.get(row.id, []))
                for row in versions
            ]
            return AssetDetail(**record.model_dump(), history=history)

    async def create(
        self,
        principal: Principal,
        kind: AssetKind,
        name: str,
        description: str,
        filename: str,
        content: bytes,
        suite: str | None = None,
        project_slug: str | None = None,
    ) -> AssetDetail:
        try:
            checked = self._rules.check(kind, filename, content, self._required(suite))
        except UnsafeFileError as error:
            async with self._database.session() as session, session.begin():
                project = await self._scope.require(
                    session, principal, project_slug, "asset.write"
                )
                RejectedUploads.record(
                    session,
                    principal,
                    project.id,
                    f"{kind.value}:{name}",
                    filename,
                    content,
                    error,
                )
            raise
        async with self._database.session() as session, session.begin():
            project = await self._scope.require(
                session, principal, project_slug, "asset.write"
            )
            asset = AssetRow(
                project_id=project.id,
                kind=kind.value,
                name=name,
                description=description,
                created_by=principal.user_id,
                created_at=datetime.now(UTC),
            )
            session.add(asset)
            try:
                await session.flush()
            except IntegrityError:
                raise ConflictError(f"a {kind.value} named '{name}' exists") from None
            await self._add_version(session, principal, asset, checked, note="")
            AuditLog.add(
                session,
                principal.user_id,
                "asset.create",
                f"{kind.value}:{name}",
                detail={"sha256": self._storage.sha256(checked.content)},
                project_id=project.id,
            )
            asset_id = asset.id
        return await self.get(principal, asset_id)

    async def add_file(
        self,
        principal: Principal,
        asset_id: int,
        filename: str,
        content: bytes,
        note: str = "",
        suite: str | None = None,
    ) -> AssetVersionCreated:
        async with self._database.session() as session:
            asset, _ = await self._open(session, principal, asset_id, write=True)
            kind = AssetKind(asset.kind)
        try:
            checked = self._rules.check(kind, filename, content, self._required(suite))
        except UnsafeFileError as error:
            async with self._database.session() as session, session.begin():
                RejectedUploads.record(
                    session,
                    principal,
                    asset.project_id,
                    f"{kind.value}:{asset.name}",
                    filename,
                    content,
                    error,
                )
            raise
        return await self._new_version(principal, asset_id, checked, note)

    async def add_rows(
        self, principal: Principal, asset_id: int, body: RowsVersion
    ) -> AssetVersionCreated:
        """A new dataset version from edited rows."""
        async with self._database.session() as session:
            asset, _ = await self._open(session, principal, asset_id, write=True)
            if asset.kind != AssetKind.DATASET.value:
                raise InvalidInputError("only a dataset has rows")
        checked = self._rules.check_rows(body.rows, self._required(body.suite))
        return await self._new_version(principal, asset_id, checked, body.note)

    async def append_rows(
        self, principal: Principal, asset_id: int, body: AppendRows
    ) -> AssetVersionCreated:
        """A new dataset version: the latest rows and ``body.rows`` after them.

        The new rows need the fields that every row of the latest version has.
        """
        async with self._database.session() as session:
            asset, _ = await self._open(session, principal, asset_id, write=True)
            if asset.kind != AssetKind.DATASET.value:
                raise InvalidInputError("only a dataset has rows")
            latest = await session.scalar(
                select(AssetVersionRow)
                .where(AssetVersionRow.asset_id == asset_id)
                .order_by(AssetVersionRow.number.desc())
                .limit(1)
            )
        existing = self._rules.parse_jsonl(
            self._storage.read(latest.sha256, MediaType.JSONL)
        )
        # Row numbers in an error count the new rows only.
        self._rules.check_rows(body.rows, list(latest.fields))
        checked = self._rules.check_rows(existing + body.rows)
        return await self._new_version(principal, asset_id, checked, body.note)

    async def rows(
        self, principal: Principal, asset_id: int, number: int, offset: int, limit: int
    ) -> AssetRows:
        async with self._database.session() as session:
            await self._open(session, principal, asset_id)
            version = await self._find_version(session, asset_id, number)
        if version.media_type != MediaType.JSONL.value:
            raise InvalidInputError("only a dataset has rows")
        content = self._storage.read(version.sha256, MediaType.JSONL)
        rows = self._rules.parse_jsonl(content)
        return AssetRows(
            number=number,
            total=len(rows),
            offset=offset,
            rows=rows[offset : offset + limit],
        )

    async def file(
        self, principal: Principal, asset_id: int, number: int
    ) -> tuple[bytes, str, str]:
        """The bytes, the HTTP media type and a file name of one version."""
        async with self._database.session() as session:
            asset, _ = await self._open(session, principal, asset_id)
            version = await self._find_version(session, asset_id, number)
        media_type = MediaType(version.media_type)
        content = self._storage.read(version.sha256, media_type)
        return (
            content,
            self.HTTP_TYPES[media_type],
            f"{asset.name}-v{number}.{media_type.value}",
        )

    async def _new_version(
        self, principal: Principal, asset_id: int, checked: CheckedFile, note: str
    ) -> AssetVersionCreated:
        async with self._database.session() as session, session.begin():
            asset, _ = await self._find(session, asset_id)
            sha = self._storage.sha256(checked.content)
            existing = await session.scalar(
                select(AssetVersionRow).where(
                    AssetVersionRow.asset_id == asset.id,
                    AssetVersionRow.sha256 == sha,
                )
            )
            if existing is not None:
                record = await self._version_record(session, existing, [])
                return AssetVersionCreated(created=False, **record.model_dump())
            row = await self._add_version(session, principal, asset, checked, note)
            AuditLog.add(
                session,
                principal.user_id,
                "asset.version",
                f"{asset.kind}:{asset.name}@{row.number}",
                reason=note,
                detail={"sha256": sha},
                project_id=asset.project_id,
            )
            record = await self._version_record(session, row, [])
            return AssetVersionCreated(created=True, **record.model_dump())

    async def _add_version(
        self,
        session: AsyncSession,
        principal: Principal,
        asset: AssetRow,
        checked: CheckedFile,
        note: str,
    ) -> AssetVersionRow:
        sha = self._storage.put(checked.content, checked.media_type)
        number = (
            await session.scalar(
                select(func.max(AssetVersionRow.number)).where(
                    AssetVersionRow.asset_id == asset.id
                )
            )
            or 0
        ) + 1
        row = AssetVersionRow(
            asset_id=asset.id,
            number=number,
            sha256=sha,
            media_type=checked.media_type.value,
            size_bytes=len(checked.content),
            rows=checked.rows,
            fields=checked.fields,
            note=note,
            created_by=principal.user_id,
            created_at=datetime.now(UTC),
        )
        session.add(row)
        await session.flush()
        return row

    def _required(self, suite: str | None) -> list[str]:
        """The fields a dataset needs to serve as the data of the suite."""
        if not suite:
            return []
        dataset = self._suites.load(suite).dataset
        fields = list(dataset.fields)
        if dataset.expected_field:
            fields.append(dataset.expected_field)
        return fields

    async def _record(
        self, session: AsyncSession, asset: AssetRow, project: str
    ) -> AssetRecord:
        latest = await session.scalar(
            select(AssetVersionRow)
            .where(AssetVersionRow.asset_id == asset.id)
            .order_by(AssetVersionRow.number.desc())
            .limit(1)
        )
        return AssetRecord(
            id=asset.id,
            project=project,
            kind=AssetKind(asset.kind),
            name=asset.name,
            description=asset.description,
            created_at=asset.created_at,
            latest=await self._version_record(session, latest, []) if latest else None,
            versions=latest.number if latest else 0,
            official=await self._official_number(session, asset),
        )

    @staticmethod
    async def _official_number(session: AsyncSession, asset: AssetRow) -> int | None:
        if asset.official_version_id is None:
            return None
        row = await session.get(AssetVersionRow, asset.official_version_id)
        return row.number if row else None

    # ----------------------------------------------------------- official

    async def mark_official(
        self, principal: Principal, asset_id: int, mark: OfficialMark
    ) -> AssetDetail:
        """G7: one version of a golden set is the official one (project
        lead). Audit: asset.official."""
        async with self._database.session() as session, session.begin():
            asset, _ = await self._open(
                session, principal, asset_id, permission=self.MARK_OFFICIAL
            )
            if asset.kind != AssetKind.DATASET.value:
                raise ConflictError(f"{asset.kind} '{asset.name}' is not a golden set")
            before = await self._official_number(session, asset)
            if mark.version is None:
                asset.official_version_id = None
            else:
                version = await self._find_version(session, asset_id, mark.version)
                asset.official_version_id = version.id
            AuditLog.add(
                session,
                principal.user_id,
                "asset.official",
                f"{asset.kind}:{asset.name}",
                reason=mark.reason,
                detail={"before": before, "after": mark.version},
                project_id=asset.project_id,
            )
        return await self.get(principal, asset_id)

    @staticmethod
    async def _version_record(
        session: AsyncSession, row: AssetVersionRow, used_by: list[str]
    ) -> AssetVersionRecord:
        author = await session.get(UserRow, row.created_by) if row.created_by else None
        return AssetVersionRecord(
            id=row.id,
            number=row.number,
            sha256=row.sha256,
            media_type=MediaType(row.media_type),
            size_bytes=row.size_bytes,
            rows=row.rows,
            fields=list(row.fields),
            note=row.note,
            created_by=author.username if author else None,
            created_at=row.created_at,
            used_by=used_by,
        )

    @staticmethod
    async def _used_by(session: AsyncSession) -> dict[int, list[str]]:
        """Asset version id -> "project/agent" of the agents whose gates use
        it. A dataset is used only by agents of its own project."""
        rows = await session.execute(
            select(ProjectRow.slug, AgentRow.slug, AgentRow.gate_settings)
            .join(AgentRow, AgentRow.project_id == ProjectRow.id)
            .where(AgentRow.gate_settings.is_not(None))
        )
        used: dict[int, list[str]] = {}
        for project, agent, settings in rows.tuples():
            version_id = (settings or {}).get("dataset_version_id")
            if version_id is not None:
                used.setdefault(version_id, []).append(f"{project}/{agent}")
        return used

    async def _open(
        self,
        session: AsyncSession,
        principal: Principal,
        asset_id: int,
        write: bool = False,
        permission: str | None = None,
    ) -> tuple[AssetRow, str]:
        """The asset and its project slug; 404 when the user does not see
        its project."""
        asset, slug = await self._find(session, asset_id)
        project = await session.get(ProjectRow, asset.project_id)
        try:
            await self._scope.check(
                session,
                principal,
                project,
                permission or ("asset.write" if write else "asset.read"),
                write or permission is not None,
            )
        except NotFoundError:
            raise NotFoundError(f"asset {asset_id} does not exist") from None
        if write or permission is not None:
            self._scope.check_open(f"'{asset.name}'", asset.archived_at)
        return asset, slug

    @staticmethod
    async def _find(session: AsyncSession, asset_id: int) -> tuple[AssetRow, str]:
        row = await session.execute(
            select(AssetRow, ProjectRow.slug)
            .join(ProjectRow, ProjectRow.id == AssetRow.project_id)
            .where(AssetRow.id == asset_id)
        )
        found = row.tuples().first()
        if found is None:
            raise NotFoundError(f"asset {asset_id} does not exist")
        return found

    @staticmethod
    async def _find_version(
        session: AsyncSession, asset_id: int, number: int
    ) -> AssetVersionRow:
        version = await session.scalar(
            select(AssetVersionRow).where(
                AssetVersionRow.asset_id == asset_id,
                AssetVersionRow.number == number,
            )
        )
        if version is None:
            raise NotFoundError(f"asset {asset_id} has no version {number}")
        return version
