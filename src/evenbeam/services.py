"""The parts of studio-core, built once from the settings.

studio-core (``StudioApp``) and the Celery worker build the same parts, so
a run executes with the same catalog, store, finishers and events in both.
"""

from typing import Any

from evenbeam.agents import RegistryService
from evenbeam.archive import ArchiveService, DescriptionService
from evenbeam.assets import UploadStorage
from evenbeam.assets.agent_datasets import AgentDatasetService
from evenbeam.assets.service import AssetService
from evenbeam.audit import AuditLog
from evenbeam.auth import (
    AccessPolicy,
    AccountService,
    AuthService,
    LoginThrottle,
    PasswordLinkService,
    Passwords,
)
from evenbeam.catalog import DatasetCatalog, PromptCatalog
from evenbeam.client.gateway import GatewayChatClient
from evenbeam.client.lab_directory import LabDirectory
from evenbeam.client.labs import LabClient
from evenbeam.config.settings import StudioConfig
from evenbeam.db import Database
from evenbeam.engine import NodeCatalog
from evenbeam.fleet import FleetService
from evenbeam.gates import (
    GateService,
    GateSettingsService,
    InputResolver,
    JudgeAgreementService,
    OwnSuiteService,
    SuiteStore,
)
from evenbeam.imports.service import TraceImportService
from evenbeam.invites import InviteService
from evenbeam.judging import ServiceDirectory
from evenbeam.labpower import LabPowerService
from evenbeam.labproxy import LabProxyService
from evenbeam.messages import MessageService
from evenbeam.nodes import StudioCatalog
from evenbeam.notes import NoteService
from evenbeam.observability import ObservabilityService
from evenbeam.operation import OperationService
from evenbeam.outbound import OutboundService, SecretBox
from evenbeam.projects import ProjectService
from evenbeam.prompts import PromptStore
from evenbeam.providers import GatewayAdminClient, ProviderService
from evenbeam.quotas import QuotaService
from evenbeam.revalidation import RevalidationService
from evenbeam.runs import (
    AnswerStore,
    CeleryLauncher,
    InlineLauncher,
    InMemoryEventBroker,
    RunEventBroker,
    RunLauncher,
    RunQueue,
    RunRunner,
    RunService,
    RunStore,
    ValkeyEventBroker,
)
from evenbeam.system import SystemStatusService
from evenbeam.trials import TrialService
from evenbeam.workflows import WorkflowStore


class StudioServices:
    def __init__(
        self,
        config: StudioConfig | None = None,
        catalog: NodeCatalog | None = None,
    ) -> None:
        self.config = config or StudioConfig.from_env()
        self.chat_client = GatewayChatClient.from_env()
        self.lab_client = LabClient.from_env()
        self.box = SecretBox.of(self.config.uploads_dir)
        resources: dict[str, Any] = {
            "chat_client": self.chat_client,
            "lab_client": self.lab_client,
            "datasets_dir": self.config.datasets_dir,
            "uploads_dir": self.config.uploads_dir,
        }
        self.catalog = catalog or StudioCatalog.build(resources)
        self.database = Database(self.config.database_url, self.box)
        self.audit = AuditLog(self.database)
        passwords, throttle = Passwords(), LoginThrottle()
        self.auth = AuthService(self.database, self.audit, passwords, throttle)
        self.accounts = AccountService(self.database, passwords, throttle)
        self.password_links = PasswordLinkService(self.database, passwords, throttle)
        self.policy = AccessPolicy.load()
        self.outbound = OutboundService(self.database, self.policy, self.chat_client)
        self.check_services = ServiceDirectory(
            self.database, self.policy, self.outbound, self.box
        )
        resources["check_services"] = self.check_services
        self.invites = InviteService(self.database, self.policy)
        self.projects = ProjectService(self.database, self.policy)
        self.notes = NoteService(self.database, self.policy)
        self.registry = RegistryService(self.database, self.policy)
        self.store = RunStore(self.database)
        self.answers = AnswerStore(self.database)
        self.broker = self._broker()
        self.runner = RunRunner(self.catalog, self.store, self.broker)
        self.labs = LabDirectory.from_env()
        launcher = self._launcher()
        self.queue = RunQueue(
            self.store,
            launcher,
            self.config.max_running,
            self.config.max_running_per_project,
        )
        self.operation = OperationService(self.database, self.policy, self.config)
        self.queue.limits = self.operation.limits
        self.runs = RunService(
            self.catalog, self.store, launcher, self.labs, self.policy, self.queue
        )
        self.runs.runner = self.runner
        self.suites = SuiteStore(self.config.suites_dir, self.config.datasets_dir)
        self.gate_settings = GateSettingsService(
            self.database, self.policy, self.suites
        )
        self.gates = GateService(
            self.database,
            self.policy,
            self.suites,
            self.runs,
            self.runner,
            self.gate_settings,
            InputResolver(self.chat_client, self.suites),
        )
        # After the gates: a run's verdict and its use are written before
        # the next run starts.
        self.quotas = QuotaService(self.database, self.policy, self.store)
        self.runs.quota = self.quotas
        self.runner.add_finisher(self.quotas)
        self.runner.add_finisher(self.queue)
        self.own_suites = OwnSuiteService(
            self.database, self.policy, self.gate_settings.library
        )
        self.datasets = DatasetCatalog(self.suites, self.config.datasets_dir)
        self.prompts = PromptCatalog(self.database, self.policy)
        self.prompt_store = PromptStore(self.database, self.policy)
        self.archive = ArchiveService(self.database, self.policy)
        self.descriptions = DescriptionService(self.database, self.policy, self.archive)
        self.workflows = WorkflowStore(self.database, self.policy)
        self.storage = UploadStorage(self.config.uploads_dir)
        self.assets = AssetService(
            self.database, self.policy, self.storage, self.suites
        )
        self.agent_datasets = AgentDatasetService(
            self.database, self.policy, self.assets, self.gate_settings, self.suites
        )
        self.imports = TraceImportService(
            self.database, self.policy, self.assets, self.storage
        )
        self.observability = ObservabilityService(self.chat_client, self.store)
        self.fleet = FleetService(self.database, self.policy, self.gates)
        self.fleet.proof_for = self.operation.proof_for
        self.messages = MessageService(
            self.database,
            self.policy,
            self.outbound,
            self.box,
            self.fleet,
            self.operation.public_url,
        )
        # The last one: a slow channel does not hold the next run back.
        self.runner.add_finisher(self.messages)
        self.registry.watcher = self.messages
        self.own_suites.tell = self.messages.tell_later
        self.revalidation = RevalidationService(
            self.database, self.policy, self.gates, self.config.nightly_max_age_days
        )
        self.revalidation.max_age = self.operation.max_age
        self.revalidation.alarm = self.messages
        self.gateway_admin = GatewayAdminClient.from_env()
        self.providers = ProviderService(
            self.database, self.policy, self.gateway_admin, self.chat_client
        )
        self.runs.pricing = self.providers
        self.runs.access = self.providers
        self.trials = TrialService(
            self.database, self.policy, self.chat_client, self.providers, self.quotas
        )
        self.agreement = JudgeAgreementService(
            self.database, self.policy, self.chat_client, self.providers, self.quotas
        )
        self.lab_power = LabPowerService(
            self.database, self.policy, self.labs, self.catalog
        )
        self.labs.off = self.lab_power.off
        self.lab_proxy = LabProxyService(
            self.database,
            self.policy,
            self.lab_client.urls,
            self.store,
            self.providers,
            self.quotas,
        )
        self.system = SystemStatusService(
            self.config.executor, self.chat_client, self.store, self.labs
        )
        self.system.nightly_on = self.operation.nightly_on

    @property
    def inline(self) -> bool:
        return self.config.executor == "inline"

    async def close(self) -> None:
        await self.runs.stop()
        await self.messages.close()
        await self.chat_client.close()
        await self.lab_client.close()
        await self.lab_proxy.close()
        await self.gateway_admin.close()
        await self.broker.close()
        await self.database.close()

    def _broker(self) -> RunEventBroker:
        if self.inline:
            return InMemoryEventBroker()
        return ValkeyEventBroker.from_url(self.config.valkey_url)

    def _launcher(self) -> RunLauncher:
        if self.inline:
            return InlineLauncher(self.runner)
        from evenbeam.worker.celery_app import StudioCelery

        return CeleryLauncher(StudioCelery.create(self.config))
