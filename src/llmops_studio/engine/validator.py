"""Checks a workflow before it runs."""

import graphlib

from pydantic import ValidationError

from .catalog import NodeCatalog
from .errors import WorkflowValidationError
from .models import ValidationIssue, Workflow, WorkflowEdge


class WorkflowValidator:
    """Finds every problem of a workflow, not only the first one.

    Checks:

    - node ids are unique and node types are known
    - each node config is valid for the config model of its type
    - each edge connects an existing output port to an existing input port
      of the same type
    - each input port has one edge at most (unless it takes ``multiple``),
      and each required input port has one
    - the graph has no cycle
    """

    def __init__(self, catalog: NodeCatalog) -> None:
        self._catalog = catalog

    def validate(self, workflow: Workflow) -> list[ValidationIssue]:
        issues = self._check_nodes(workflow)
        issues += self._check_edges(workflow)
        issues += self._check_inputs(workflow)
        issues += self._check_cycles(workflow)
        return issues

    def ensure_valid(self, workflow: Workflow) -> None:
        issues = self.validate(workflow)
        if issues:
            raise WorkflowValidationError(issues)

    def _check_nodes(self, workflow: Workflow) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        seen: set[str] = set()
        for node in workflow.nodes:
            if node.id in seen:
                issues.append(
                    ValidationIssue(
                        code="duplicate_node",
                        message=f"node id '{node.id}' is used more than once",
                        node=node.id,
                    )
                )
            seen.add(node.id)
            if not self._catalog.has(node.type):
                issues.append(
                    ValidationIssue(
                        code="unknown_type",
                        message=f"node '{node.id}': unknown type '{node.type}'",
                        node=node.id,
                    )
                )
                continue
            try:
                self._catalog.get(node.type).config_model.model_validate(node.config)
            except ValidationError as error:
                for detail in error.errors():
                    field = ".".join(str(part) for part in detail["loc"])
                    issues.append(
                        ValidationIssue(
                            code="invalid_config",
                            message=f"node '{node.id}': {field}: {detail['msg']}",
                            node=node.id,
                        )
                    )
        return issues

    def _check_edges(self, workflow: Workflow) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for edge in workflow.edges:
            issue = self._check_edge(workflow, edge)
            if issue is not None:
                issues.append(issue)
        return issues

    def _check_edge(
        self, workflow: Workflow, edge: WorkflowEdge
    ) -> ValidationIssue | None:
        source, target = workflow.node(edge.source), workflow.node(edge.target)
        for end, node in ((edge.source, source), (edge.target, target)):
            if node is None:
                return ValidationIssue(
                    code="unknown_node",
                    message=f"edge refers to unknown node '{end}'",
                    node=end,
                )
        if not self._catalog.has(source.type) or not self._catalog.has(target.type):
            return None  # already reported by _check_nodes
        output = self._catalog.get(source.type).spec.output(edge.source_port)
        if output is None:
            return ValidationIssue(
                code="unknown_port",
                message=f"node '{source.id}' has no output '{edge.source_port}'",
                node=source.id,
                port=edge.source_port,
            )
        port = self._catalog.get(target.type).spec.input(edge.target_port)
        if port is None:
            return ValidationIssue(
                code="unknown_port",
                message=f"node '{target.id}' has no input '{edge.target_port}'",
                node=target.id,
                port=edge.target_port,
            )
        if output.type is not port.type:
            return ValidationIssue(
                code="type_mismatch",
                message=(
                    f"'{source.id}.{output.name}' ({output.type.value}) cannot "
                    f"connect to '{target.id}.{port.name}' ({port.type.value})"
                ),
                node=target.id,
                port=port.name,
            )
        return None

    def _check_inputs(self, workflow: Workflow) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for node in workflow.nodes:
            if not self._catalog.has(node.type):
                continue
            connected = [
                edge.target_port for edge in workflow.edges if edge.target == node.id
            ]
            for port in self._catalog.get(node.type).spec.inputs:
                count = connected.count(port.name)
                if count > 1 and not port.multiple:
                    issues.append(
                        ValidationIssue(
                            code="multiple_edges",
                            message=(
                                f"input '{node.id}.{port.name}' has {count} edges; "
                                "an input takes one edge"
                            ),
                            node=node.id,
                            port=port.name,
                        )
                    )
                elif count == 0 and port.required:
                    issues.append(
                        ValidationIssue(
                            code="missing_input",
                            message=f"required input '{node.id}.{port.name}' has no edge",
                            node=node.id,
                            port=port.name,
                        )
                    )
        return issues

    @staticmethod
    def _check_cycles(workflow: Workflow) -> list[ValidationIssue]:
        graph = {node.id: workflow.upstream(node.id) for node in workflow.nodes}
        try:
            graphlib.TopologicalSorter(graph).prepare()
        except graphlib.CycleError as error:
            cycle = error.args[1]
            return [
                ValidationIssue(
                    code="cycle",
                    message="workflow has a cycle: " + " -> ".join(cycle),
                    node=cycle[0],
                )
            ]
        return []
