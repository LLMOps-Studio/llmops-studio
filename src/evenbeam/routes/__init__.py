from .admin import AdminRoutes
from .agent_datasets import AgentDatasetRoutes
from .agents import AgentRoutes
from .archive import ArchiveRoutes
from .assets import AssetRoutes
from .auth import AuthRoutes
from .catalog import CatalogRoutes
from .fleet import FleetRoutes
from .gates import GateRoutes
from .imports import ImportRoutes
from .invites import InviteRoutes
from .labs import LabProxyRoutes
from .messages import MessageRoutes
from .nodes import NodeRoutes
from .notes import NoteRoutes
from .operation import OperationRoutes
from .platform import PlatformRoutes
from .projects import ProjectRoutes
from .prompts import PromptRoutes
from .providers import ProviderRoutes
from .quotas import QuotaRoutes
from .revalidation import RevalidationRoutes
from .runs import RunRoutes
from .suites import OwnSuiteRoutes
from .system import SystemRoutes
from .trials import TrialRoutes
from .workflows import WorkflowRoutes

__all__ = [
    "AdminRoutes",
    "AgentDatasetRoutes",
    "AgentRoutes",
    "ArchiveRoutes",
    "AssetRoutes",
    "AuthRoutes",
    "CatalogRoutes",
    "FleetRoutes",
    "GateRoutes",
    "ImportRoutes",
    "InviteRoutes",
    "LabProxyRoutes",
    "MessageRoutes",
    "NodeRoutes",
    "NoteRoutes",
    "OperationRoutes",
    "OwnSuiteRoutes",
    "PlatformRoutes",
    "ProjectRoutes",
    "PromptRoutes",
    "ProviderRoutes",
    "QuotaRoutes",
    "RevalidationRoutes",
    "RunRoutes",
    "SystemRoutes",
    "TrialRoutes",
    "WorkflowRoutes",
]
