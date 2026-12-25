"""Models of sign-in, sessions, keys and roles."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class Role(str, Enum):
    """A role in a team. A team lead is a lead in every project of the team."""

    VIEWER = "viewer"
    ENGINEER = "engineer"
    LEAD = "lead"


class ProjectRole(str, Enum):
    """A role in one team project. A team member without one sees the
    project's name only. Each role may do all that the roles before it may."""

    VIEWER = "viewer"
    # Reads, runs gates and writes notes; changes no agent, version or asset.
    REVIEWER = "reviewer"
    ENGINEER = "engineer"
    LEAD = "lead"

    @property
    def rank(self) -> int:
        return list(ProjectRole).index(self)

    def at_most(self, cap: "ProjectRole | None") -> "ProjectRole":
        """This role, lowered to ``cap``."""
        return self if cap is None or self.rank <= cap.rank else cap


class Principal(BaseModel):
    """The signed-in user of one request, or the system scheduler."""

    # None only for the system principal of scheduled jobs.
    user_id: int | None
    username: str
    display_name: str
    is_admin: bool
    # team slug -> role
    roles: dict[str, Role]
    # team project slug -> role in that project
    project_roles: dict[str, ProjectRole] = {}
    # A project API key: the only project of the request, and its most role.
    key_project: str | None = None
    key_role: ProjectRole | None = None
    # "session" (browser cookie) or "api_key" (bearer)
    via: str
    csrf_token: str | None = None

    @classmethod
    def system(cls) -> "Principal":
        """Scheduled jobs (nightly gates). Audit entries have no actor."""
        return cls(
            user_id=None,
            username="system",
            display_name="System scheduler",
            is_admin=True,
            roles={},
            via="system",
        )


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class SessionGrant(BaseModel):
    """A new session. ``token`` goes only into the httpOnly cookie."""

    token: str
    csrf_token: str
    expires_at: datetime
    principal: Principal


class MeResponse(BaseModel):
    user_id: int
    username: str
    display_name: str
    is_admin: bool
    roles: dict[str, Role]
    # team slug -> permissions, so the UI hides what the user cannot do
    permissions: dict[str, list[str]]
    # team project slug -> role and permissions in that project
    project_roles: dict[str, ProjectRole] = {}
    project_permissions: dict[str, list[str]] = {}
    admin_permissions: list[str]


class UserCreate(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    display_name: str = Field(default="", max_length=200)
    # None: a service account that uses API keys only.
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    is_admin: bool = False


class UserRecord(BaseModel):
    id: int
    username: str
    display_name: str
    is_admin: bool
    is_active: bool


class UserUpdate(BaseModel):
    """What an admin changes of another user; only the fields that change."""

    is_active: bool | None = None
    is_admin: bool | None = None


class ProfileUpdate(BaseModel):
    """What a user changes of the own account. The username stays: records
    and API clients name the user with it."""

    display_name: str = Field(max_length=200)

    @field_validator("display_name")
    @classmethod
    def _one_line(cls, value: str) -> str:
        name = " ".join(value.split())
        if not name or not name.isprintable():
            raise ValueError("give a name of visible characters")
        return name


class PasswordReset(BaseModel):
    """A new password without the old one: with a link, or from the command
    line of the server."""

    password: str = Field(min_length=12, max_length=1024)


class PasswordChange(BaseModel):
    """A new password that the user sets."""

    current: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=12, max_length=1024)


class PasswordLinkCreated(BaseModel):
    """The token is shown once. The page of the link is ``/password/<token>``."""

    token: str
    expires_at: datetime


class PasswordLinkPreview(BaseModel):
    username: str
    # The account has no password yet.
    first: bool
    expires_at: datetime


class PasswordLinkRecord(BaseModel):
    """What a user sees of the links that an admin made for them."""

    id: int
    created_by: str | None
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None
    cancelled_at: datetime | None
    seen_at: datetime | None
    # True: the link still works.
    open: bool


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=90, ge=1, le=365)
    # A key of one project (for CI): it works only there. None: like the user.
    project: str | None = None
    # The most the key may do in the project; at most the user's own role.
    # None: the user's role.
    role: ProjectRole | None = None


class ApiKeyRecord(BaseModel):
    prefix: str
    name: str
    project: str | None = None
    role: ProjectRole | None = None
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


class ApiKeyCreated(ApiKeyRecord):
    # Shown once; only its hash is stored.
    key: str
