"""Trace imports: upload a trace file, map it to golden set fields, review
the candidate rows and add the accepted ones to a dataset.

The service is not in the package's ``__init__``: it needs the asset
service, and the assets do not need the imports.
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.assets.models import (
    AppendRows,
    AssetKind,
    MediaType,
)
from evenbeam.assets.service import AssetService
from evenbeam.assets.storage import UploadStorage
from evenbeam.auth import AccessPolicy, Principal
from evenbeam.db import Database
from evenbeam.db.tables import (
    AssetRow,
    CandidateRow,
    ProjectRow,
    TraceImportRow,
    UserRow,
)
from evenbeam.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnsafeFileError,
)
from evenbeam.projects import ProjectScope
from evenbeam.uploads.audit import RejectedUploads
from evenbeam.uploads.guard import UploadGuard

from .mapping import RecordPaths, TraceMapper
from .models import (
    AcceptCandidates,
    AcceptResult,
    CandidateCounts,
    CandidateRecord,
    CandidateStatus,
    CandidateUpdate,
    FieldMapping,
    ImportDetail,
    ImportMapped,
    ImportRecord,
    TraceFormat,
    TraceReadReport,
    TraceRecord,
)
from .readers import TraceReaders


class TraceImportService:
    READ = "asset.read"
    WRITE = "asset.write"
    SAMPLES: ClassVar[int] = 5
    SKIPPED_SHOWN: ClassVar[int] = 20

    def __init__(
        self,
        database: Database,
        policy: AccessPolicy,
        assets: AssetService,
        storage: UploadStorage,
        guard: UploadGuard | None = None,
    ) -> None:
        self._database = database
        self._scope = ProjectScope(policy)
        self._assets = assets
        self._storage = storage
        self._guard = guard or UploadGuard()

    # ------------------------------------------------------------------ imports

    async def create(
        self,
        principal: Principal,
        project: str | None,
        trace_format: TraceFormat,
        filename: str,
        content: bytes,
    ) -> ImportDetail:
        """Read the file and keep it; candidates come with the mapping."""
        try:
            self._guard.check(content, self.media_type(trace_format))
        except UnsafeFileError as error:
            async with self._database.session() as session, session.begin():
                row = await self._scope.require(session, principal, project, self.WRITE)
                RejectedUploads.record(
                    session, principal, row.id, "import", filename, content, error
                )
            raise
        report = TraceReaders.read(trace_format, content)
        if not report.records:
            raise InvalidInputError(
                "the file has no trace records"
                + (f" ({len(report.skipped)} skipped)" if report.skipped else "")
            )
        sha = self._storage.put(content, self.media_type(trace_format))
        async with self._database.session() as session, session.begin():
            row = await self._scope.require(session, principal, project, self.WRITE)
            imported = TraceImportRow(
                project_id=row.id,
                format=trace_format.value,
                filename=filename[:255],
                sha256=sha,
                records=len(report.records),
                skipped=len(report.skipped),
                mapping=None,
                created_by=principal.user_id,
                created_at=datetime.now(UTC),
            )
            session.add(imported)
            await session.flush()
            record = await self._record(session, imported)
        return self._detail(record, report)

    async def all(
        self, principal: Principal, project: str | None
    ) -> "list[ImportRecord]":
        async with self._database.session() as session:
            ids = await self._scope.ids(session, principal, project)
            rows = await session.scalars(
                select(TraceImportRow)
                .where(
                    TraceImportRow.project_id.in_(ids),
                    TraceImportRow.archived_at.is_(None),
                )
                .order_by(TraceImportRow.id.desc())
            )
            return [await self._record(session, row) for row in rows]

    async def get(self, principal: Principal, import_id: int) -> ImportDetail:
        async with self._database.session() as session:
            row = await self._open(session, principal, import_id)
            record = await self._record(session, row)
        return self._detail(record, self._read(row))

    async def map(
        self, principal: Principal, import_id: int, mapping: FieldMapping
    ) -> ImportMapped:
        """Make the candidates of the import with ``mapping``. Pending
        candidates of an earlier mapping are replaced; reviewed ones stay."""
        mapper = TraceMapper(mapping)
        async with self._database.session() as session:
            row = await self._open(session, principal, import_id, write=True)
        report = self._read(row)
        async with self._database.session() as session, session.begin():
            row = await session.get(TraceImportRow, import_id)
            await session.execute(
                delete(CandidateRow).where(
                    CandidateRow.import_id == import_id,
                    CandidateRow.status == CandidateStatus.PENDING.value,
                )
            )
            known = set(
                await session.scalars(
                    select(CandidateRow.content_hash).where(
                        CandidateRow.project_id == row.project_id
                    )
                )
            )
            free = await self._left_behind(session, row.project_id)
            created = duplicates = 0
            for trace in report.records:
                content_hash = self.content_hash(trace)
                if content_hash in free:
                    old = free.pop(content_hash)
                    old.import_id = import_id
                    old.fields = mapper.row(trace).fields
                    old.status = CandidateStatus.PENDING.value
                    old.reviewed_by = old.reviewed_at = None
                    created += 1
                    continue
                if content_hash in known:
                    duplicates += 1
                    continue
                known.add(content_hash)
                session.add(
                    CandidateRow(
                        import_id=import_id,
                        project_id=row.project_id,
                        trace_id=trace.trace_id[:255],
                        fields=mapper.row(trace).fields,
                        status=CandidateStatus.PENDING.value,
                        content_hash=content_hash,
                    )
                )
                created += 1
            row.mapping = mapping.model_dump(mode="json")
            await session.flush()
            record = await self._record(session, row)
        return ImportMapped(
            **record.model_dump(), created=created, duplicates=duplicates
        )

    # --------------------------------------------------------------- candidates

    async def candidates(
        self,
        principal: Principal,
        import_id: int,
        status: CandidateStatus | None,
        offset: int,
        limit: int,
    ) -> "list[CandidateRecord]":
        async with self._database.session() as session:
            await self._open(session, principal, import_id)
            query = select(CandidateRow).where(CandidateRow.import_id == import_id)
            if status is not None:
                query = query.where(CandidateRow.status == status.value)
            rows = list(
                await session.scalars(
                    query.order_by(CandidateRow.id).offset(offset).limit(limit)
                )
            )
            names = await self._usernames(session, {r.reviewed_by for r in rows})
        return [self._candidate(row, names) for row in rows]

    async def update(
        self, principal: Principal, candidate_id: int, body: CandidateUpdate
    ) -> CandidateRecord:
        async with self._database.session() as session, session.begin():
            row = await session.get(CandidateRow, candidate_id)
            if row is None:
                raise NotFoundError(f"candidate {candidate_id} does not exist")
            try:
                await self._open(session, principal, row.import_id, write=True)
            except NotFoundError:
                raise NotFoundError(
                    f"candidate {candidate_id} does not exist"
                ) from None
            if row.status == CandidateStatus.ACCEPTED.value:
                raise ConflictError(
                    f"candidate {candidate_id} is in a dataset; edit the dataset"
                )
            if body.fields is not None:
                if set(body.fields) != set(row.fields):
                    raise InvalidInputError(
                        "the fields must be the fields of the mapping: "
                        + ", ".join(sorted(row.fields))
                    )
                row.fields = body.fields
            if body.status is not None:
                row.status = body.status.value
                rejected = body.status == CandidateStatus.REJECTED
                row.reviewed_by = principal.user_id if rejected else None
                row.reviewed_at = datetime.now(UTC) if rejected else None
            await session.flush()
            names = await self._usernames(session, {row.reviewed_by})
            return self._candidate(row, names)

    async def accept(
        self, principal: Principal, import_id: int, body: AcceptCandidates
    ) -> AcceptResult:
        """The candidates as one new version of a dataset of the project."""
        async with self._database.session() as session:
            imported = await self._open(session, principal, import_id, write=True)
            project = await session.get(ProjectRow, imported.project_id)
            project_slug = project.slug
            rows = await self._pending(session, import_id, body.candidate_ids)
            if body.dataset_id is not None:
                await self._same_project(session, body.dataset_id, imported)
        content = [row.fields for row in rows]
        if body.dataset_id is not None:
            version = await self._assets.append_rows(
                principal, body.dataset_id, AppendRows(rows=content, note=body.note)
            )
            asset_id, number, version_id = body.dataset_id, version.number, version.id
        else:
            detail = await self._assets.create(
                principal,
                AssetKind.DATASET,
                body.new_dataset_name,
                body.note,
                "imported.jsonl",
                "".join(json.dumps(fields) + "\n" for fields in content).encode(),
                body.suite,
                project_slug,
            )
            asset_id, number, version_id = (
                detail.id,
                detail.latest.number,
                detail.latest.id,
            )
        async with self._database.session() as session, session.begin():
            now = datetime.now(UTC)
            for row in await session.scalars(
                select(CandidateRow).where(CandidateRow.id.in_(body.candidate_ids))
            ):
                row.status = CandidateStatus.ACCEPTED.value
                row.dataset_version_id = version_id
                row.reviewed_by = principal.user_id
                row.reviewed_at = now
        return AcceptResult(asset_id=asset_id, number=number, accepted=len(rows))

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def media_type(trace_format: TraceFormat) -> MediaType:
        return MediaType.JSONL if trace_format == TraceFormat.JSONL else MediaType.JSON

    @staticmethod
    def content_hash(record: TraceRecord) -> str:
        canonical = json.dumps(
            record.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _read(self, row: TraceImportRow) -> TraceReadReport:
        trace_format = TraceFormat(row.format)
        content = self._storage.read(row.sha256, self.media_type(trace_format))
        return TraceReaders.read(trace_format, content)

    def _detail(self, record: ImportRecord, report: TraceReadReport) -> ImportDetail:
        return ImportDetail(
            **record.model_dump(),
            paths=RecordPaths.found(report.records[:50]),
            samples=report.records[: self.SAMPLES],
            skipped_records=report.skipped[: self.SKIPPED_SHOWN],
        )

    async def _open(
        self,
        session: AsyncSession,
        principal: Principal,
        import_id: int,
        write: bool = False,
    ) -> TraceImportRow:
        """The import; 404 when the user does not see its project."""
        row = await session.get(TraceImportRow, import_id)
        if row is None or row.archived_at is not None:
            raise NotFoundError(f"import {import_id} does not exist")
        project = await session.get(ProjectRow, row.project_id)
        try:
            await self._scope.check(
                session, principal, project, self.WRITE if write else self.READ, write
            )
        except NotFoundError:
            raise NotFoundError(f"import {import_id} does not exist") from None
        return row

    @staticmethod
    async def _pending(
        session: AsyncSession, import_id: int, ids: "list[int]"
    ) -> "list[CandidateRow]":
        """The candidates in the order of ``ids``; each must be a pending
        candidate of the import with every field filled."""
        found = {
            row.id: row
            for row in await session.scalars(
                select(CandidateRow).where(
                    CandidateRow.id.in_(ids), CandidateRow.import_id == import_id
                )
            )
        }
        rows = []
        for candidate_id in dict.fromkeys(ids):
            row = found.get(candidate_id)
            if row is None:
                raise NotFoundError(
                    f"import {import_id} has no candidate {candidate_id}"
                )
            if row.status != CandidateStatus.PENDING.value:
                raise ConflictError(f"candidate {candidate_id} is {row.status}")
            missing = TraceImportService.missing(row.fields)
            if missing:
                raise InvalidInputError(
                    f"candidate {candidate_id} has no value for " + ", ".join(missing),
                    details=[{"candidate": candidate_id, "missing": missing}],
                )
            rows.append(row)
        return rows

    @staticmethod
    async def _left_behind(
        session: AsyncSession, project_id: int
    ) -> dict[str, CandidateRow]:
        """Candidates of archived imports that went into no dataset. The same
        record in a new file takes them over."""
        rows = await session.scalars(
            select(CandidateRow)
            .join(TraceImportRow, TraceImportRow.id == CandidateRow.import_id)
            .where(
                CandidateRow.project_id == project_id,
                CandidateRow.status != CandidateStatus.ACCEPTED.value,
                TraceImportRow.archived_at.is_not(None),
            )
        )
        return {row.content_hash: row for row in rows}

    @staticmethod
    async def _same_project(
        session: AsyncSession, dataset_id: int, imported: TraceImportRow
    ) -> None:
        asset = await session.get(AssetRow, dataset_id)
        if asset is None or asset.project_id != imported.project_id:
            raise NotFoundError(f"asset {dataset_id} does not exist")
        if asset.kind != AssetKind.DATASET.value:
            raise InvalidInputError("only a dataset has rows")

    @staticmethod
    def missing(fields: dict[str, Any]) -> "list[str]":
        return [name for name, value in fields.items() if value in (None, "")]

    @staticmethod
    async def _usernames(session: AsyncSession, ids: set[int | None]) -> dict[int, str]:
        wanted = [user_id for user_id in ids if user_id is not None]
        if not wanted:
            return {}
        rows = await session.execute(
            select(UserRow.id, UserRow.username).where(UserRow.id.in_(wanted))
        )
        return dict(rows.tuples().all())

    @classmethod
    def _candidate(cls, row: CandidateRow, names: dict[int, str]) -> CandidateRecord:
        return CandidateRecord(
            id=row.id,
            import_id=row.import_id,
            trace_id=row.trace_id,
            fields=row.fields,
            missing=cls.missing(row.fields),
            status=CandidateStatus(row.status),
            dataset_version_id=row.dataset_version_id,
            reviewed_by=names.get(row.reviewed_by) if row.reviewed_by else None,
            reviewed_at=row.reviewed_at,
        )

    async def _record(self, session: AsyncSession, row: TraceImportRow) -> ImportRecord:
        project = await session.get(ProjectRow, row.project_id)
        counts = dict(
            (
                await session.execute(
                    select(CandidateRow.status, func.count())
                    .where(CandidateRow.import_id == row.id)
                    .group_by(CandidateRow.status)
                )
            )
            .tuples()
            .all()
        )
        names = await self._usernames(session, {row.created_by})
        return ImportRecord(
            id=row.id,
            project=project.slug,
            format=TraceFormat(row.format),
            filename=row.filename,
            sha256=row.sha256,
            records=row.records,
            skipped=row.skipped,
            mapping=FieldMapping.model_validate(row.mapping) if row.mapping else None,
            created_by=names.get(row.created_by) if row.created_by else None,
            created_at=row.created_at,
            counts=CandidateCounts(**counts),
        )
