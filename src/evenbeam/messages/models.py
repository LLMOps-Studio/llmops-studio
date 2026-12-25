"""Where the messages of a team or a project go."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from evenbeam.outbound import HostState


class ChannelWay(StrEnum):
    # The project uses the address of its team.
    TEAM = "team"
    OWN = "own"
    # No message leaves; the inbox shows everything.
    INBOX = "inbox"


class Channel(BaseModel):
    # Never the full address: who has it can write to the channel. Empty: none.
    host: str = ""
    # Whether an admin allowed the host; None: no address.
    state: HostState | None = None
    # A live version fails or was not checked; something waits for approval.
    on_action: bool = True
    # One message each morning, also when all is good.
    morning: bool = False
    last_sent_at: datetime | None = None
    last_error: str = ""


class TeamChannel(Channel):
    team: str


class ProjectChannel(Channel):
    project: str
    way: ChannelWay
    also_team: bool = False


class ChannelSave(BaseModel):
    # None: keep the address; empty: remove it.
    url: str | None = Field(default=None, max_length=2000)
    on_action: bool = True
    morning: bool = False


class TeamChannelSave(ChannelSave):
    pass


class ProjectChannelSave(ChannelSave):
    way: ChannelWay
    also_team: bool = False
