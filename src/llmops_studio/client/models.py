"""Models of the gateway client."""

from pydantic import BaseModel


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatReply(BaseModel):
    output: str
    latency_s: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
