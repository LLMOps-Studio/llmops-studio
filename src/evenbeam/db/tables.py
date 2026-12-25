"""Database tables of studio-core.

Schema changes go through Alembic migrations (db/migrations/versions);
these classes and the latest migration must describe the same schema.
"""

from datetime import date, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .sealed import SealedJson, SealedText
from .types import UtcDateTime


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSON,
        datetime: UtcDateTime(),
    }


class RunRow(Base):
    """One execution of a workflow."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    workflow_name: Mapped[str] = mapped_column(String(200), index=True)
    # The workflow as it was when the run started, so a later edit of the
    # workflow does not change what the run shows.
    workflow: Mapped[dict[str, Any]]
    params: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(20), index=True)
    created_at: Mapped[datetime] = mapped_column(index=True)
    finished_at: Mapped[datetime | None]
    # Set when the run stopped outside the engine, e.g. a worker crash.
    error: Mapped[str | None] = mapped_column(SealedText)
    # Written by the executor while the run executes; a run without a
    # fresh heartbeat lost its worker.
    heartbeat_at: Mapped[datetime | None]
    # When the queue gave the run to an executor; None while it is queued.
    launched_at: Mapped[datetime | None]
    # The saved workflow version the run started from; empty for an unsaved
    # workflow and for a gate.
    workflow_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_versions.id", ondelete="SET NULL"), index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    # The stopped or broken run whose answers this run uses.
    continue_from: Mapped[str | None] = mapped_column(String(32))
    # The hash of the dataset files that the workflow names by path; empty
    # when it names none. A continued run needs the same files.
    file_print: Mapped[str | None] = mapped_column(String(64))

    nodes: Mapped[list["NodeRunRow"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="NodeRunRow.id",
        lazy="selectin",
    )


class NodeRunRow(Base):
    """The state and result of one node in one run."""

    __tablename__ = "node_runs"
    __table_args__ = (UniqueConstraint("run_id", "node_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str] = mapped_column(String(100))
    node_type: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    outputs: Mapped[dict[str, Any] | None] = mapped_column(SealedJson)
    error_type: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(SealedText)
    # How many answers the node wants; None: it asks for none.
    total: Mapped[int | None]

    run: Mapped[RunRow] = relationship(back_populates="nodes")


class RunAnswerRow(Base):
    """One answer of a run that did not succeed yet, kept as it arrived."""

    __tablename__ = "run_answers"
    __table_args__ = (UniqueConstraint("run_id", "node_id", "item_id", "rerun"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    node_id: Mapped[str] = mapped_column(String(100))
    item_id: Mapped[str] = mapped_column(Text)
    rerun: Mapped[int]
    row: Mapped[dict[str, Any]] = mapped_column(SealedJson)
    at: Mapped[datetime]


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(SealedText)
    # argon2id hash; None for a service account that signs in with keys only.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime]


class SessionRow(Base):
    """A browser session. The cookie holds the token; only its hash is here."""

    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime] = mapped_column(index=True)


class ApiKeyRow(Base):
    """A bearer key for CI and service accounts. Only the hash is stored;
    the prefix identifies the key in lists and logs."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # A key of one project: it works in that project only, with at most
    # ``role``. None: the key works like the user.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]


class TeamRow(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    # True: a rollback to an earlier production version needs a PASS too.
    rollback_needs_gate: Mapped[bool] = mapped_column(
        default=False, server_default=false()
    )
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class MembershipRow(Base):
    """A role of one user in one team."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "team_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))


class PasswordLinkRow(Base):
    """A link with which one user sets the own password. Only the hash of
    the token is stored. The old password works until the link is used."""

    __tablename__ = "password_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    # When the user said that they saw the change.
    seen_at: Mapped[datetime | None]


class InviteRow(Base):
    """A sign-up link of one team. Only the token's hash is stored; the
    prefix names the link in lists. A person who opens the link picks a
    username and a password and joins the team (and, optionally, one team
    project) with the roles of the link."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    project_role: Mapped[str | None] = mapped_column(String(20))
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    max_uses: Mapped[int]
    uses: Mapped[int] = mapped_column(default=0)
    revoked_at: Mapped[datetime | None]


class ProjectRow(Base):
    """A workspace of agents, datasets, prompts, workflows and runs.

    A project belongs to one user (a personal project) or to one team.
    A user sees their own personal projects and the projects of their teams.
    """

    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(
            "(team_id IS NULL) <> (owner_user_id IS NULL)", name="one_owner"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="RESTRICT"), index=True
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class ProjectMemberRow(Base):
    """A role of one team member in one team project."""

    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    added_at: Mapped[datetime]


class AgentRow(Base):
    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("project_id", "slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    slug: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(20), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    on_call: Mapped[str] = mapped_column(String(200), default="")
    # GateSettings: the dataset version and the tightened thresholds.
    gate_settings: Mapped[dict[str, Any] | None]
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class AgentVersionRow(Base):
    """An immutable agent version. A new model, prompt, tool or parameter
    makes a new content hash and a new version."""

    __tablename__ = "agent_versions"
    __table_args__ = (
        UniqueConstraint("agent_id", "number"),
        UniqueConstraint("agent_id", "content_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[int] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    content_hash: Mapped[str] = mapped_column(String(64))
    spec: Mapped[dict[str, Any]]
    stage: Mapped[str] = mapped_column(String(20), index=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]


class GateRunRow(Base):
    """A gate result, always bound to a version hash and a suite hash."""

    __tablename__ = "gate_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_version_id: Mapped[int] = mapped_column(
        ForeignKey("agent_versions.id", ondelete="CASCADE"), index=True
    )
    baseline_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_versions.id", ondelete="SET NULL")
    )
    suite: Mapped[str] = mapped_column(String(200))
    suite_hash: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("runs.id", ondelete="SET NULL")
    )
    verdict: Mapped[str | None] = mapped_column(String(20))
    # GateSummary of the finished run: rates, latency and checks.
    summary: Mapped[dict[str, Any] | None]
    # Provider, upstream model and digest of each model, dataset and corpus
    # sha256 when the gate started; its hash is part of the reuse key.
    resolved: Mapped[dict[str, Any] | None]
    resolved_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(index=True)
    # Who started the gate: manual (a person), ci (an API key) or nightly.
    trigger: Mapped[str] = mapped_column(String(20), default="manual")
    # The inputs that differ from the last gate of the same version and
    # suite: [{field, before, after}]. None: no earlier gate to compare.
    changes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)


class AssetRow(Base):
    """A dataset or a corpus of a project. Its content is in its versions."""

    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("project_id", "kind", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
    # The official version of a golden set (dataset), marked by a project
    # lead; None: no version is official.
    official_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="SET NULL", use_alter=True)
    )


class AssetVersionRow(Base):
    """An immutable file of an asset, stored under its sha256."""

    __tablename__ = "asset_versions"
    __table_args__ = (
        UniqueConstraint("asset_id", "number"),
        UniqueConstraint("asset_id", "sha256"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("assets.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    media_type: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int]
    # Rows of a JSONL file; None for a document.
    rows: Mapped[int | None]
    # Keys that every row has; empty for a document.
    fields: Mapped[list[str]] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]


class TraceImportRow(Base):
    """A trace file that a user uploaded to make golden set rows from."""

    __tablename__ = "trace_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    format: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255))
    # The file is in the uploads under this sha256.
    sha256: Mapped[str] = mapped_column(String(64))
    records: Mapped[int]
    skipped: Mapped[int]
    # Target field -> path in a record; None until the user maps the file.
    mapping: Mapped[dict[str, Any] | None]
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Set: deleted by a user. The row stays and can come back.
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class CandidateRow(Base):
    """A row of a golden set made from one trace record, before review.

    ``content_hash`` is the hash of the trace record: the same record
    gives no second candidate in the project.
    """

    __tablename__ = "candidate_rows"
    __table_args__ = (UniqueConstraint("project_id", "content_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_id: Mapped[int] = mapped_column(
        ForeignKey("trace_imports.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    trace_id: Mapped[str] = mapped_column(String(255))
    fields: Mapped[dict[str, Any]] = mapped_column(SealedJson)
    status: Mapped[str] = mapped_column(String(20), index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    # The dataset version that the row went into when it was accepted.
    dataset_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="SET NULL")
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None]


class PromptRow(Base):
    __tablename__ = "prompts"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class PromptVersionRow(Base):
    """An immutable prompt text. The same text gives the same version."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("prompt_id", "number"),
        UniqueConstraint("prompt_id", "content_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prompt_id: Mapped[int] = mapped_column(
        ForeignKey("prompts.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    system: Mapped[str] = mapped_column(Text, default="")
    template: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]


class WorkflowRow(Base):
    """A saved Studio workflow of a project."""

    __tablename__ = "workflows"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class WorkflowVersionRow(Base):
    """An immutable workflow. The same workflow gives the same version; the
    node positions (layout) are not part of its hash."""

    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "number"),
        UniqueConstraint("workflow_id", "content_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    yaml: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    layout: Mapped[dict[str, Any]] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime]


class AuditRow(Base):
    """Who did what to which object, and why. Rows are only added."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(index=True)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(SealedText, default="")
    # The project of the change; None for platform and team changes.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), index=True
    )
    detail: Mapped[dict[str, Any]] = mapped_column(SealedJson)


class NoteRow(Base):
    """G8: a plain note on an agent, a version, a gate run or a dataset
    version of a project. A note can ask for an answer: it stays open in the
    inbox of the owner until somebody solves it."""

    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # agent, version, gate or dataset_version
    target_kind: Mapped[str] = mapped_column(String(20))
    # The agent slug, "agent@number", the gate run id or the dataset version id.
    target: Mapped[str] = mapped_column(String(200), index=True)
    author_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    body: Mapped[str] = mapped_column(SealedText)
    # Set: deleted by a user. The row stays for the records.
    deleted_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
    needs_answer: Mapped[bool] = mapped_column(default=False, server_default=false())
    solved_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    solved_at: Mapped[datetime | None]
    # When the author changed the text; None: never.
    edited_at: Mapped[datetime | None]


class ProviderProjectRow(Base):
    """A project that may use a provider. A provider with no row is open to
    every project; a provider with rows only to those projects. A provider
    in ``provider_limits`` without rows is open to no project."""

    __tablename__ = "provider_projects"
    __table_args__ = (UniqueConstraint("provider", "project_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )


class ProviderLimitRow(Base):
    """A provider that only the projects in ``provider_projects`` may use."""

    __tablename__ = "provider_limits"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime]


class ProviderPriceRow(Base):
    """The price of one provider per 1M tokens, set by a platform admin.
    No row: the price is 0 and no cost is shown."""

    __tablename__ = "provider_prices"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    input_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    output_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime]


class AppSettingRow(Base):
    """A setting of the installation that an admin changed in the app. No
    row: the value of the environment."""

    __tablename__ = "app_settings"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]]
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime]


class OutboundHostRow(Base):
    """An address outside Evenbeam, and what the admin decided about it."""

    __tablename__ = "outbound_hosts"

    host: Mapped[str] = mapped_column(String(300), primary_key=True)
    # asked, allowed or refused
    state: Mapped[str] = mapped_column(String(20))
    purpose: Mapped[str] = mapped_column(String(100))
    asked_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    asked_at: Mapped[datetime]
    decided_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class CheckServiceRow(Base):
    """A web service of a project that checks answers. The address and the
    signing key are encrypted."""

    __tablename__ = "check_services"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    host: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(Text)
    secret: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Set: deleted by a user. The row stays and can come back.
    archived_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class OwnSuiteRow(Base):
    """A gate that a project made itself. The draft can change; a published
    version cannot."""

    __tablename__ = "own_suites"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    # The suite that the draft started from, e.g. "extraction@1".
    base: Mapped[str] = mapped_column(String(200))
    draft: Mapped[dict[str, Any]]
    # draft, proposed or published (no change since the last version)
    state: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    changed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Set: deleted by a user. The row stays and can come back.
    archived_at: Mapped[datetime | None]
    changed_at: Mapped[datetime]


class OwnSuiteVersionRow(Base):
    """A published gate. It does not change any more."""

    __tablename__ = "own_suite_versions"
    __table_args__ = (UniqueConstraint("suite_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    suite_id: Mapped[int] = mapped_column(
        ForeignKey("own_suites.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    content: Mapped[dict[str, Any]]
    published_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime]


class MessageChannelRow(Base):
    """Where the messages of a team go, or of one project that has its own
    choice. The address is encrypted: it lets anybody write there."""

    __tablename__ = "message_channels"
    __table_args__ = (
        CheckConstraint("(team_id IS NULL) <> (project_id IS NULL)", name="one_place"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    team_id: Mapped[int | None] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), unique=True
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    # team (a project follows its team), own or inbox (no message leaves)
    way: Mapped[str] = mapped_column(String(20))
    host: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str | None] = mapped_column(Text)
    # A person must act: a live version fails, something waits for approval.
    on_action: Mapped[bool] = mapped_column(default=True)
    # One message each morning, also when all is good.
    morning: Mapped[bool] = mapped_column(default=False)
    # A project with its own address tells the team's address too.
    also_team: Mapped[bool] = mapped_column(default=False)
    last_sent_at: Mapped[datetime | None]
    last_error: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime]


class RevalidationNightRow(Base):
    """One nightly check of the production versions."""

    __tablename__ = "revalidation_nights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(index=True)
    # None: the scheduler; else the admin who started it.
    started_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class RevalidationRow(Base):
    """What the nightly check did with one production version."""

    __tablename__ = "revalidations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    night_id: Mapped[int] = mapped_column(
        ForeignKey("revalidation_nights.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    agent_version_id: Mapped[int] = mapped_column(
        ForeignKey("agent_versions.id", ondelete="CASCADE")
    )
    # ran, skipped or error.
    outcome: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text, default="")
    changes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    gate_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("gate_runs.id", ondelete="SET NULL")
    )


class ProjectQuotaRow(Base):
    """The daily limits of one project (G9). No row or None: no limit."""

    __tablename__ = "project_quotas"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    requests_per_day: Mapped[int | None]
    tokens_per_day: Mapped[int | None]
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime]


class ProjectUsageRow(Base):
    """Model requests and tokens of one project on one day (UTC)."""

    __tablename__ = "project_usage"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
