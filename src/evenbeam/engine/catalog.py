"""The catalog of node types that a workflow can use."""

from collections.abc import Mapping
from typing import Any

from .errors import DuplicateNodeTypeError, UnknownNodeTypeError
from .models import NodeSpec
from .node import Node


class NodeCatalog:
    def __init__(self, resources: Mapping[str, Any] | None = None) -> None:
        self._nodes: dict[str, type[Node]] = {}
        self._resources: Mapping[str, Any] = resources or {}

    def register(self, node_class: type[Node]) -> type[Node]:
        node_type = node_class.spec.type
        if node_type in self._nodes:
            raise DuplicateNodeTypeError(node_type)
        self._nodes[node_type] = node_class
        return node_class

    def get(self, node_type: str) -> type[Node]:
        try:
            return self._nodes[node_type]
        except KeyError:
            raise UnknownNodeTypeError(node_type) from None

    def has(self, node_type: str) -> bool:
        return node_type in self._nodes

    def create(self, node_id: str, node_type: str, config: dict[str, Any]) -> Node:
        node_class = self.get(node_type)
        return node_class(
            node_id, node_class.config_model.model_validate(config), self._resources
        )

    def specs(self) -> list[NodeSpec]:
        return [node_class.spec for node_class in self._nodes.values()]

    def describe(self) -> list[dict[str, Any]]:
        """Specs with the config JSON Schema, sorted by category and type.

        This is the body of ``GET /api/v1/nodes``: the UI builds the palette
        and the config forms from it.
        """
        return [
            {
                **node_class.spec.model_dump(mode="json"),
                "config_schema": node_class.config_model.model_json_schema(),
            }
            for node_class in sorted(
                self._nodes.values(),
                key=lambda node_class: (node_class.spec.category, node_class.spec.type),
            )
        ]
