from .admin import AdminRoutes
from .agents import AgentRoutes
from .assets import AssetRoutes
from .auth import AuthRoutes
from .catalog import CatalogRoutes
from .fleet import FleetRoutes
from .gates import GateRoutes
from .nodes import NodeRoutes
from .prompts import PromptRoutes
from .runs import RunRoutes
from .system import SystemRoutes
from .workflows import WorkflowRoutes

__all__ = [
    "AdminRoutes",
    "AgentRoutes",
    "AssetRoutes",
    "AuthRoutes",
    "CatalogRoutes",
    "FleetRoutes",
    "GateRoutes",
    "NodeRoutes",
    "PromptRoutes",
    "RunRoutes",
    "SystemRoutes",
    "WorkflowRoutes",
]
