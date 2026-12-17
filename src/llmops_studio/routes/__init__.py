from .admin import AdminRoutes
from .agent_datasets import AgentDatasetRoutes
from .agents import AgentRoutes
from .assets import AssetRoutes
from .auth import AuthRoutes
from .catalog import CatalogRoutes
from .fleet import FleetRoutes
from .gates import GateRoutes
from .imports import ImportRoutes
from .nodes import NodeRoutes
from .projects import ProjectRoutes
from .prompts import PromptRoutes
from .providers import ProviderRoutes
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
    "NodeRoutes",
    "ProjectRoutes",
    "PromptRoutes",
    "ProviderRoutes",
    "RunRoutes",
    "SystemRoutes",
    "WorkflowRoutes",
]
