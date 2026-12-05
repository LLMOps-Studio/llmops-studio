"""The base class of every workflow node."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel

from .models import NodeSpec, RunContext


class NodeConfig(BaseModel):
    """Config of a node without settings. Subclass it for nodes with settings."""

    model_config = {"extra": "forbid"}


class Node(ABC):
    """A step of a workflow.

    A subclass sets ``spec`` (ports, timeout, retries) and ``config_model``
    (a Pydantic model; the UI form is generated from its JSON Schema) and
    implements ``run``.

    ``run`` receives one value per connected input port and returns one
    value per output port. Nodes do not see each other's state: data moves
    only on edges.

    ``resources`` holds shared services that the catalog owner provides,
    such as the gateway client. The engine does not look into it.
    """

    spec: ClassVar[NodeSpec]
    config_model: ClassVar[type[NodeConfig]] = NodeConfig

    def __init__(
        self,
        node_id: str,
        config: NodeConfig,
        resources: Mapping[str, Any] | None = None,
    ) -> None:
        self.node_id = node_id
        self.config = config
        self.resources: Mapping[str, Any] = resources or {}

    @abstractmethod
    async def run(
        self, inputs: dict[str, Any], context: RunContext
    ) -> dict[str, Any]: ...
