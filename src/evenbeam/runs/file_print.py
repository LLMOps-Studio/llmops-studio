"""Tells whether the files of a workflow are the same as at its start."""

import hashlib

from evenbeam.engine import NodeCatalog, Workflow


class FilePrint:
    """One hash of the dataset files that a workflow names by path.

    The workflow holds its prompts and models, and an uploaded file has its
    hash there. A file by its path can change between two runs.
    """

    NODE = "dataset_loader"

    def __init__(self, catalog: NodeCatalog) -> None:
        self._catalog = catalog

    def of(self, workflow: Workflow) -> str | None:
        """None: no file is named by path, or one cannot be read. The run
        itself then tells what is wrong with the file."""
        total = hashlib.sha256()
        found = False
        for node in workflow.nodes:
            if node.type != self.NODE or node.config.get("sha256"):
                continue
            try:
                loader = self._catalog.create(node.id, node.type, node.config)
                content = loader.file().read_bytes()
            except (OSError, ValueError):
                return None
            total.update(f"{node.id}:{hashlib.sha256(content).hexdigest()};".encode())
            found = True
        return total.hexdigest() if found else None

    def names_paths(self, workflow: Workflow) -> bool:
        return any(
            node.type == self.NODE and not node.config.get("sha256")
            for node in workflow.nodes
        )
