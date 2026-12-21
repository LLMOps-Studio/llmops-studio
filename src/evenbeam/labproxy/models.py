"""Models of the lab proxy."""

from pydantic import BaseModel


class LabReply(BaseModel):
    """The answer of a lab, passed to the browser as it is."""

    status: int
    content: bytes
    media_type: str
