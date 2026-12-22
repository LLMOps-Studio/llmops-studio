"""Models of team invite links."""

from datetime import datetime

from pydantic import BaseModel, Field

from evenbeam.auth import ProjectRole, Role


class InviteCreate(BaseModel):
    role: Role = Role.ENGINEER
    # A project of the same team. The person also gets ``project_role`` in it.
    project: str | None = None
    project_role: ProjectRole | None = None
    expires_in_days: int = Field(default=7, ge=1, le=30)
    max_uses: int = Field(default=25, ge=1, le=500)


class InviteRecord(BaseModel):
    prefix: str
    team: str
    role: Role
    project: str | None
    project_role: ProjectRole | None
    created_by: str | None
    created_at: datetime
    expires_at: datetime
    max_uses: int
    uses: int
    revoked: bool
    # Not revoked, not expired and not used up.
    active: bool


class InviteCreated(BaseModel):
    """The token is shown once. The sign-up page is ``/join/<token>``."""

    token: str
    invite: InviteRecord


class InvitePreview(BaseModel):
    """What the sign-up page shows before the person signs up."""

    team: str
    team_name: str
    role: Role
    project: str | None
    project_name: str | None
    project_role: ProjectRole | None
    expires_at: datetime


class InviteAccept(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    display_name: str = Field(default="", max_length=200)
    password: str = Field(min_length=12, max_length=1024)
