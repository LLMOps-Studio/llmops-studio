"""A question to a model and its answer. Nothing of it is stored."""

from pydantic import BaseModel, Field


class TrialQuestion(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=20_000)
    # Instructions for the model (the system message).
    system: str = Field(default="", max_length=20_000)
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=512, ge=1, le=4096)


class TrialAnswer(BaseModel):
    model: str
    output: str
    latency_s: float
    ttft_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    # None: the gateway did not count the tokens.
    tokens_per_s: float | None = None
