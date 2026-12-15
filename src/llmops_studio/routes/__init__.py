from .admin import AdminRoutes
from .agents import AgentRoutes
from .auth import AuthRoutes
from .catalog import CatalogRoutes
from .fleet import FleetRoutes
from .gates import GateRoutes
from .nodes import NodeRoutes
from .runs import RunRoutes
from .system import SystemRoutes

__all__ = [
    "AdminRoutes",
    "AgentRoutes",
    "AuthRoutes",
    "CatalogRoutes",
    "FleetRoutes",
    "GateRoutes",
    "NodeRoutes",
    "RunRoutes",
    "SystemRoutes",
]
