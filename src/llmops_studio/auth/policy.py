"""Who may do what: the role matrix of roles.yaml."""

from pathlib import Path
from typing import Any

import yaml

from llmops_studio.errors import ForbiddenError

from .models import MeResponse, Principal, ProjectRole, Role


class AccessPolicy:
    DEFAULT_FILE = Path(__file__).parent / "roles.yaml"

    def __init__(
        self, role_permissions: dict[str, frozenset[str]], admin_only: frozenset[str]
    ) -> None:
        self._roles = role_permissions
        self.admin_only = admin_only

    @classmethod
    def load(cls, path: Path | None = None) -> "AccessPolicy":
        data = yaml.safe_load((path or cls.DEFAULT_FILE).read_text(encoding="utf-8"))
        roles: dict[str, Any] = data["roles"]
        resolved: dict[str, frozenset[str]] = {}
        for name in roles:
            resolved[name] = cls._resolve(roles, name, ())
        return cls(resolved, frozenset(data.get("admin_only", [])))

    @classmethod
    def _resolve(
        cls, roles: dict[str, Any], name: str, seen: tuple[str, ...]
    ) -> frozenset[str]:
        if name in seen:
            raise ValueError(f"roles.yaml: role '{name}' extends itself")
        role = roles[name]
        permissions = frozenset(role.get("permissions", []))
        parent = role.get("extends")
        if parent:
            permissions |= cls._resolve(roles, parent, (*seen, name))
        return permissions

    def permissions(self, role: Role | ProjectRole) -> frozenset[str]:
        """The permissions of a team role or a project role."""
        return self._roles.get(role.value, frozenset())

    def allows(self, principal: Principal, permission: str, team: str | None) -> bool:
        """``team`` None: the permission in at least one team."""
        if principal.is_admin:
            return True
        if permission in self.admin_only:
            return False
        if principal.key_project is not None and permission != "team.read":
            # A project key acts in its project only (ProjectScope).
            return False
        if team is None:
            return any(
                permission in self.permissions(role)
                for role in principal.roles.values()
            )
        role = principal.roles.get(team)
        return role is not None and permission in self.permissions(role)

    def require(
        self, principal: Principal, permission: str, team: str | None = None
    ) -> None:
        if not self.allows(principal, permission, team):
            where = f" in team '{team}'" if team else ""
            raise ForbiddenError(f"'{principal.username}' may not {permission}{where}")

    def describe(self, principal: Principal) -> MeResponse:
        """The user and what they may do, for the UI to hide what they cannot."""
        return MeResponse(
            user_id=principal.user_id,
            username=principal.username,
            display_name=principal.display_name,
            is_admin=principal.is_admin,
            roles=principal.roles,
            permissions={
                team: sorted(self.permissions(role))
                for team, role in principal.roles.items()
            },
            admin_permissions=sorted(self.admin_only) if principal.is_admin else [],
            project_roles=principal.project_roles,
            project_permissions={
                project: sorted(self.permissions(role))
                for project, role in principal.project_roles.items()
            },
        )
