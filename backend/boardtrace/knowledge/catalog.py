"""Validate the packaged knowledge corpus and resolve its references."""

from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Literal

import networkx as nx
from pydantic import TypeAdapter

from ..domain.constraints import VERSION
from ..schemas.api import KnowledgeResult
from ..schemas.common import Code, Message, PowerState, Text, WireModel, require_unique
from ..schemas.eda import Rule, SourceCitation, TestTemplate
from ..schemas.knowledge import AnalogTopology, FailureAssessment
from .calculators import MODELS


class SourceEntry(WireModel):
    citation: SourceCitation
    accessed_on: date
    applicable_parts: list[Code]
    scope: Text
    reuse: Text


class TemplateEntry(TestTemplate):
    purpose: Text
    expected_evidence: Text


class RuleEntry(Message):
    rule: Rule
    normal_mechanism: Text
    tags: list[Code]
    terms: list[Text]
    part_numbers: list[Code]
    part_prefixes: list[Code]
    net_aliases: list[Code]
    pin_roles: list[Code]
    operating_modes: list[Code]
    power_states: list[PowerState]
    topology: AnalogTopology | None = None
    template_ids: list[Code]
    fmea: list[FailureAssessment]

    def published(self, templates: list[TestTemplate]) -> Rule:
        return self.rule.model_copy(update={"test_templates": templates})


class FaultNode(WireModel):
    node_id: Code
    label: Text
    operator: Literal["and", "or", "leaf"]
    children: list[Code]
    rule_ids: list[Code]


class FaultTree(Message):
    tree_id: Code
    root: Code
    limitations: Text
    nodes: list[FaultNode]

    def validate_links(self, rules: dict[str, RuleEntry]) -> None:
        nodes = {node.node_id: node for node in self.nodes}
        require_unique((node.node_id for node in self.nodes), "fault tree node")
        graph = nx.DiGraph()
        graph.add_nodes_from(nodes)
        for node in self.nodes:
            require_unique(node.children, "fault tree child")
            if node.operator == "leaf":
                if node.children or not node.rule_ids or any(key not in rules for key in node.rule_ids):
                    raise ValueError(f"Invalid leaf links in {self.tree_id}")
                if any(rules[key].rule.data_mode != "real" for key in node.rule_ids):
                    raise ValueError(f"Real fault tree references mock guidance in {self.tree_id}")
            elif node.rule_ids or len(node.children) < 2 or any(key not in nodes for key in node.children):
                raise ValueError(f"Invalid gate links in {self.tree_id}")
            graph.add_edges_from((node.node_id, key) for key in node.children)
        if self.root not in nodes or not nx.is_directed_acyclic_graph(graph) or len(nx.descendants(graph, self.root)) + 1 != len(nodes):
            raise ValueError(f"Invalid fault tree structure in {self.tree_id}")


POWER_GATES = {
    PowerState.OFF: {"DISCONNECTED", "STORED_ENERGY_SAFE", "USER_CONFIRMED_SAFE"},
    PowerState.ON: {"BOARD_LIMITS_CONFIRMED", "CURRENT_LIMIT_SET", "REFERENCE_GROUND_CONFIRMED",
                    "INSTRUMENT_RATED", "USER_CONFIRMED_SAFE"},
}


class Catalog:
    def __init__(self, sources, templates, entries, trees):
        self.sources = {item.citation.source_id: item for item in sources}
        self.templates = {item.template_id: item for item in templates}
        self.entries = {item.rule.rule_id: item for item in entries}
        self.trees = {item.tree_id: item for item in trees}
        if (len(self.sources), len(self.templates), len(self.entries), len(self.trees)) != (
            len(sources), len(templates), len(entries), len(trees)
        ):
            raise ValueError("Duplicate catalog ID")
        KnowledgeResult(**VERSION, rules=[entry.rule for entry in entries], sources=[item.citation for item in sources])
        for template in templates:
            if not POWER_GATES.get(template.power_state, set()) <= set(template.safety_prerequisites):
                raise ValueError(f"Incomplete safety gate: {template.template_id}")
        for entry in entries:
            rule = entry.rule
            require_unique(entry.template_ids, "catalog template reference")
            require_unique((mode.mode for mode in entry.fmea), "FMEA mode")
            if rule.test_templates or any(key not in self.templates for key in entry.template_ids):
                raise ValueError(f"Invalid template links: {rule.rule_id}")
            if not entry.fmea or not entry.template_ids or set(mode.mode for mode in entry.fmea) != {
                mode.mode for mode in rule.failure_modes
            }:
                raise ValueError(f"Incomplete FMEA or template: {rule.rule_id}")
            if rule.normal_model and rule.normal_model.calculator_id is not None:
                if rule.normal_model.calculator_id not in MODELS or rule.review_state != "verified_source":
                    raise ValueError(f"Unapproved calculator link: {rule.rule_id}")
            if entry.topology and any(value is None for value in entry.topology.model_dump().values()):
                raise ValueError(f"Incomplete topology pattern: {rule.rule_id}")
        for tree in trees:
            tree.validate_links(self.entries)
        for model in MODELS.values():
            if any(key not in self.sources or self.sources[key].citation.review_state != "verified_source" for key in model.sources):
                raise ValueError("Calculator requires verified source citations")


@lru_cache(maxsize=1)
def load_catalog() -> Catalog:
    data = files("boardtrace_knowledge_data")

    def read(model, folder, name):
        return TypeAdapter(list[model]).validate_json(data.joinpath(folder, name).read_bytes())

    return Catalog(read(SourceEntry, "sources", "index.json"), read(TemplateEntry, "templates", "tests.json"),
                   read(RuleEntry, "rules", "fmea.json"), read(FaultTree, "rules", "fta.json"))
