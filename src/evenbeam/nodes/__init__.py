"""The node types of studio-core (P0 catalog)."""

from collections.abc import Mapping
from typing import Any

from evenbeam.engine import Node, NodeCatalog

from .checks import (
    DeterminismCheckNode,
    LatencyProfileNode,
    MatchScorerNode,
    SchemaCheckNode,
)
from .decide import ComparePairedNode, GateNode
from .generate import GenerateNode
from .judge import ModelJudgeNode, ServiceCheckNode
from .lab_sets import (
    MemoryChatSetNode,
    MemoryConsistencyCheckNode,
    SchemaExtractSetNode,
    SchemaProbeSetNode,
)
from .labs import (
    CodeReviewNode,
    MemoryChatNode,
    MemoryConsistencyNode,
    PromptEvaluateNode,
    PromptRunNode,
    RagBenchmarkNode,
    SchemaExtractNode,
    SchemaProbeNode,
)
from .rag import FaithfulnessNode, RetrieveNode
from .report import ReportNode
from .review import CodeReviewSetNode, FindingsScorerNode
from .sources import DatasetLoaderNode, ModelRefNode, PromptTemplateNode


class StudioCatalog:
    NODES: tuple[type[Node], ...] = (
        DatasetLoaderNode,
        ModelRefNode,
        PromptTemplateNode,
        GenerateNode,
        SchemaCheckNode,
        MatchScorerNode,
        DeterminismCheckNode,
        LatencyProfileNode,
        ComparePairedNode,
        GateNode,
        ReportNode,
        CodeReviewNode,
        SchemaExtractNode,
        SchemaProbeNode,
        MemoryChatNode,
        MemoryConsistencyNode,
        PromptRunNode,
        PromptEvaluateNode,
        RagBenchmarkNode,
        RetrieveNode,
        FaithfulnessNode,
        CodeReviewSetNode,
        FindingsScorerNode,
        ModelJudgeNode,
        ServiceCheckNode,
        SchemaExtractSetNode,
        SchemaProbeSetNode,
        MemoryChatSetNode,
        MemoryConsistencyCheckNode,
    )

    @classmethod
    def build(cls, resources: Mapping[str, Any] | None = None) -> NodeCatalog:
        """``resources``: ``chat_client`` (GatewayChatClient) for generate,
        ``lab_client`` (LabClient) for the lab nodes, ``datasets_dir`` and
        ``uploads_dir`` for dataset_loader, ``uploads_dir`` for the corpus of
        rag_benchmark, ``check_services`` (ServiceDirectory) for
        service_check."""
        catalog = NodeCatalog(resources)
        for node_class in cls.NODES:
            catalog.register(node_class)
        return catalog
