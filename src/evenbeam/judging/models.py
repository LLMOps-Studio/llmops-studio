"""What a judge reads and what it says; the check services of a project."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from evenbeam.outbound import HostState


class JudgedAnswer(BaseModel):
    item_id: str
    # The fields of the dataset item, e.g. the question.
    fields: dict[str, Any] = Field(default_factory=dict)
    expected: str | None = None
    answer: str


class Verdict(BaseModel):
    good: bool
    # The own words of the judge.
    text: str = ""
    latency_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class CheckServiceSave(BaseModel):
    url: str = Field(min_length=8, max_length=500)


class CheckServiceRecord(BaseModel):
    """A web service of the user that checks answers."""

    project: str
    name: str
    # Without path and query: they can hold a token.
    host: str
    # Whether an admin allowed requests to the host.
    state: HostState
    created_by: str | None
    created_at: datetime


class CheckServiceCreated(CheckServiceRecord):
    # Signs each request. Shown once; None when an address changed.
    secret: str | None = None


class ServiceTrial(BaseModel):
    """One made-up answer for the service, to see that it works."""

    answer: str = Field(default="Hello", max_length=5000)
    question: str = Field(default="", max_length=5000)
    expected: str | None = Field(default=None, max_length=5000)
