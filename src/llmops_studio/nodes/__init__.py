"""The node types of studio-core (P0 catalog)."""

from llmops_studio.engine import Node, NodeCatalog


class StudioCatalog:
    # The P0 nodes are added here as they are written.
    NODES: tuple[type[Node], ...] = ()

    @classmethod
    def build(cls) -> NodeCatalog:
        catalog = NodeCatalog()
        for node_class in cls.NODES:
            catalog.register(node_class)
        return catalog
