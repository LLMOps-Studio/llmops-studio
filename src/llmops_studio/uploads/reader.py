"""Reads an upload without taking more than the size limit into memory."""

from typing import ClassVar

from fastapi import UploadFile

from llmops_studio.errors import InvalidInputError


class UploadReader:
    """The bytes of an upload, refused as soon as they pass the limit."""

    MAX_BYTES: ClassVar[int] = 10 * 1024 * 1024

    @classmethod
    async def read(cls, file: UploadFile) -> bytes:
        content = await file.read(cls.MAX_BYTES + 1)
        if len(content) > cls.MAX_BYTES:
            raise InvalidInputError(
                f"the file is over the limit of {cls.MAX_BYTES} bytes"
            )
        return content
