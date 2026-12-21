"""An asset by name: the version that a gate reads now.

A version spec or a gate setting can name a corpus or a dataset instead of
one fixed sha256. The gate then reads the official version (G7) of the
asset, or its latest version when no version is official. The nightly gate
sees a new sha256 as a changed input and runs the version again.
"""

import re
from typing import ClassVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from llmops_studio.db.tables import AssetRow, AssetVersionRow


class AssetRefs:
    SHA256: ClassVar[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")

    @classmethod
    def is_sha256(cls, ref: str) -> bool:
        return bool(cls.SHA256.match(ref))

    @staticmethod
    async def current(
        session: AsyncSession, project_id: int, kind: str, name: str
    ) -> AssetVersionRow | None:
        """The official version of the asset, else its latest; None when the
        project has no such asset."""
        asset = await session.scalar(
            select(AssetRow).where(
                AssetRow.project_id == project_id,
                AssetRow.kind == kind,
                AssetRow.name == name,
            )
        )
        if asset is None:
            return None
        if asset.official_version_id is not None:
            official = await session.get(AssetVersionRow, asset.official_version_id)
            if official is not None:
                return official
        return await session.scalar(
            select(AssetVersionRow)
            .where(AssetVersionRow.asset_id == asset.id)
            .order_by(AssetVersionRow.number.desc())
            .limit(1)
        )

    @classmethod
    async def sha256(
        cls, session: AsyncSession, project_id: int, kind: str, ref: str
    ) -> str | None:
        """The sha256 of ``ref``: itself when it is one, else the current
        version of the named asset."""
        if cls.is_sha256(ref):
            return ref
        version = await cls.current(session, project_id, kind, ref)
        return version.sha256 if version is not None else None
