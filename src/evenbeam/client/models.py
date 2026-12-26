"""Models of the gateway client."""

from pydantic import BaseModel


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatReply(BaseModel):
    output: str
    latency_s: float
    # Seconds to the first token of a streamed answer; None when unknown.
    ttft_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class LabStatus(BaseModel):
    name: str
    # The compose profile that starts the lab (make up STACK=...).
    profile: str
    # False: the lab does not run in this deployment; the UI hides it.
    installed: bool
    healthy: bool
    # An admin turned the lab off in the app.
    off: bool = False
