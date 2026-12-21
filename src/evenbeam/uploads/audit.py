"""Audit entries of refused uploads."""

import hashlib

from sqlalchemy.ext.asyncio import AsyncSession

from evenbeam.audit import AuditLog
from evenbeam.auth.models import Principal
from evenbeam.errors import UnsafeFileError


class RejectedUploads:
    """Writes ``upload.rejected`` for an upload that a content check
    refused: who sent it, to which project, the file name, its sha256 and
    the reason. The file itself is not stored."""

    ACTION = "upload.rejected"
    MAX_FILENAME = 255

    @classmethod
    def record(
        cls,
        session: AsyncSession,
        principal: Principal,
        project_id: int,
        target: str,
        filename: str,
        content: bytes,
        error: UnsafeFileError,
    ) -> None:
        AuditLog.add(
            session,
            principal.user_id,
            cls.ACTION,
            target,
            reason=error.message,
            detail={
                "filename": filename[: cls.MAX_FILENAME],
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            },
            project_id=project_id,
        )
