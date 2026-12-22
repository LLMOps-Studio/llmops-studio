from .admin import AdminRoutes
from .agent_datasets import AgentDatasetRoutes
from .agents import AgentRoutes
from .assets import AssetRoutes
from .auth import AuthRoutes
from .catalog import CatalogRoutes
from .fleet import FleetRoutes
from .gates import GateRoutes
from .imports import ImportRoutes
from .invites import InviteRoutes
from .labs import LabProxyRoutes
from .nodes import NodeRoutes
from .notes import NoteRoutes
from .projects import ProjectRoutes
from .prompts import PromptRoutes
from .providers import ProviderRoutes
from .quotas import QuotaRoutes
from .revalidation import RevalidationRoutes
from .runs import RunRoutes
from .system import SystemRoutes
from .workflows import WorkflowRoutes

__all__ = [
    "AdminRoutes",
    "AgentDatasetRoutes",
    "AgentRoutes",
    "AssetRoutes",
    "AuthRoutes",
    "CatalogRoutes",
    "FleetRoutes",
    "GateRoutes",
    "ImportRoutes",
    "InviteRoutes",
    "LabProxyRoutes",
    "NodeRoutes",
    "NoteRoutes",
    "ProjectRoutes",
    "PromptRoutes",
    "ProviderRoutes",
    "QuotaRoutes",
    "RevalidationRoutes",
    "RunRoutes",
    "SystemRoutes",
    "WorkflowRoutes",
]
