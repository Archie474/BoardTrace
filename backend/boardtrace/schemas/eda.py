"""Normalized design, safe artifact metadata and knowledge payloads."""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from .common import (
    Code, DataMode, Digest, Finite, Identifier, Instrument, MappingStatus, Message, PowerState,
    RequiredTrue, Revision, Risk, SafetyPrerequisite, Text, UtcTime, WireModel, require_unique,
)
from .planning import VisualReference


class Artifact(Message):
    artifact_id: Identifier
    session_id: Identifier
    mime: Literal["image/png", "image/jpeg", "image/webp", "application/json", "application/pdf",
                  "text/plain", "text/markdown", "text/csv", "application/zip"]
    size_bytes: Revision
    sha256: Digest
    project_revision: Digest | None
    data_mode: DataMode
    source: Literal["user_upload", "eda_capture", "report", "mock"]
    created_at: UtcTime
    display_name: Annotated[str, StringConstraints(
        max_length=128, pattern=r"^[^./\\:\x00-\x1f][^/\\:\x00-\x1f]{0,127}$"
    )] | None = None

    @model_validator(mode="after")
    def origin(self) -> Self:
        if self.source == "mock" and self.data_mode != "mock":
            raise ValueError("mock artifact cannot be marked real")
        return self


class Component(WireModel):
    refdes: Code
    part_number: Text | None
    package: Text | None
    pin_ids: list[Code]
    source_ref: Code | None


class Pin(WireModel):
    id: Code
    refdes: Code
    pin_number: Code
    pin_name: Text | None
    net_id: Code | None
    role: Literal["unknown", "power", "ground", "input", "output", "bidirectional", "passive"]
    source_ref: Code | None


class Net(WireModel):
    id: Code
    name: Text | None
    pin_ids: list[Code]


class PcbLocation(WireModel):
    refdes: Code
    pin_number: Code
    pad_id: Code | None
    side: Literal["top", "bottom", "inner", "unknown"]
    layer: Code | None = None
    x: Finite | None
    y: Finite | None
    unit: Literal["mm", "mil", "um"] | None
    coordinate_frame: Code | None
    mapping_status: MappingStatus
    artifact_id: Identifier | None

    @model_validator(mode="after")
    def verified_location(self) -> Self:
        fields = (self.pad_id, self.layer, self.x, self.y, self.unit, self.coordinate_frame)
        if self.mapping_status == "confirmed":
            if self.side == "unknown" or any(value is None for value in fields):
                raise ValueError("confirmed location requires pad, coordinates, unit, frame, side and layer")
        elif any(value is not None for value in (self.x, self.y, self.unit, self.coordinate_frame)):
            raise ValueError("unconfirmed location cannot expose precise coordinates")
        return self


class CircuitMetadata(WireModel):
    project_name: Text
    eda_version: Text | None
    cli_version: Text | None
    board_revision: Text | None
    captured_at: UtcTime


class Provenance(WireModel):
    source_ref: Code
    kind: Literal["schematic", "netlist", "bom", "pcb", "user_image", "mock"]
    artifact_id: Identifier | None
    detail: Text


class CircuitSnapshot(Message):
    snapshot_id: Identifier
    session_id: Identifier
    source: Literal["eda_cli", "offline_copy", "user_export", "mock"]
    data_mode: DataMode
    project_revision: Digest
    completeness: Literal["complete", "partial"]
    metadata: CircuitMetadata
    components: list[Component]
    pins: list[Pin]
    nets: list[Net]
    pcb_locations: list[PcbLocation]
    visual_refs: list[VisualReference]
    warnings: list[Text]
    provenance: list[Provenance]

    @model_validator(mode="after")
    def topology_integrity(self) -> Self:
        if (self.source == "mock") != (self.data_mode == "mock"):
            raise ValueError("circuit provenance differs from mode")
        components = {item.refdes: item for item in self.components}
        pins = {item.id: item for item in self.pins}
        nets = {item.id: item for item in self.nets}
        if (len(components), len(pins), len(nets)) != (len(self.components), len(self.pins), len(self.nets)):
            raise ValueError("duplicate topology ID")
        for component in self.components:
            require_unique(component.pin_ids, "component pin reference")
            if any(pin not in pins or pins[pin].refdes != component.refdes for pin in component.pin_ids):
                raise ValueError("component references an unknown or foreign pin")
        for net in self.nets:
            require_unique(net.pin_ids, "net pin reference")
            if any(pin not in pins or pins[pin].net_id != net.id for pin in net.pin_ids):
                raise ValueError("net references an unknown or foreign pin")
        for pin in self.pins:
            if pin.refdes not in components or pin.id not in components[pin.refdes].pin_ids:
                raise ValueError("pin missing from owning component")
            if pin.net_id is not None and (pin.net_id not in nets or pin.id not in nets[pin.net_id].pin_ids):
                raise ValueError("pin missing from its net")
        pin_locators = {(pin.refdes, pin.pin_number) for pin in self.pins}
        if any((location.refdes, location.pin_number) not in pin_locators for location in self.pcb_locations):
            raise ValueError("PCB location references an unknown pin")
        if any(ref.project_revision != self.project_revision for ref in self.visual_refs):
            raise ValueError("mixed visual and circuit revisions")
        return self


class SourceCitation(WireModel):
    source_id: Code
    title: Text
    publisher: Text
    revision: Text
    locator: Text
    url: Annotated[str, StringConstraints(pattern=r"^https://[A-Za-z0-9.-]+([:/?#][^\s@]*)?$")] | None
    artifact_id: Identifier | None
    review_state: Literal["verified_source", "needs_review", "deprecated"]

    @model_validator(mode="after")
    def resolvable_citation(self) -> Self:
        if self.url is None and self.artifact_id is None:
            raise ValueError("citation requires HTTPS or authorized document artifact")
        return self


class NormalModel(WireModel):
    calculator_id: Code | None
    formula: Text | None
    validity: list[Text]


class FailureMode(WireModel):
    mode: Code
    effect: Text


class TestTemplate(WireModel):
    template_id: Code
    instrument: list[Instrument] = Field(min_length=1)
    power_state: PowerState
    risk_level: Risk
    safety_prerequisites: list[SafetyPrerequisite]
    requires_safety_gate: RequiredTrue


class Rule(Message):
    rule_id: Code
    version: Annotated[str, StringConstraints(pattern=r"^[0-9]+\.[0-9]+(\.[0-9]+)?$")]
    module: Code
    category: Literal["component", "topology", "symptom", "failure_mode", "test_method",
                      "safety", "instrument", "repair_verification"]
    symptoms: list[Code]
    applies_if: list[Text]
    requires: list[Code]
    normal_model: NormalModel | None
    failure_modes: list[FailureMode]
    test_templates: list[TestTemplate]
    candidate_priority: Literal["high", "medium", "low", "context_dependent"]
    source_ids: list[Code] = Field(min_length=1)
    review_state: Literal["verified_source", "needs_review", "deprecated"]
    limitations: list[Text]
    data_mode: DataMode


class GraphNode(WireModel):
    id: Code
    kind: Literal["component", "pin", "net"]
    label: Text


class GraphEdge(WireModel):
    kind: Literal["belongs_to", "connects"]
    source: Code
    target: Code


class FunctionModule(WireModel):
    module_id: Code
    label: Text
    members: list[Code]
    confidence: Literal["confirmed", "tentative", "unknown"]
    evidence_refs: list[Code]


class FunctionalDependency(WireModel):
    source_module: Code
    target_module: Code
    relation: Literal["supply", "signal", "control", "feedback", "unknown"]


class GraphView(Message):
    snapshot_id: Identifier
    project_revision: Digest
    data_mode: DataMode
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    modules: list[FunctionModule]
    dependencies: list[FunctionalDependency]
    warnings: list[Text]

    @model_validator(mode="after")
    def typed_edges(self) -> Self:
        nodes = {node.id: node.kind for node in self.nodes}
        modules = {module.module_id for module in self.modules}
        if len(nodes) != len(self.nodes) or len(modules) != len(self.modules):
            raise ValueError("duplicate graph ID")
        for edge in self.edges:
            target = "component" if edge.kind == "belongs_to" else "net"
            if (nodes.get(edge.source), nodes.get(edge.target)) != ("pin", target):
                raise ValueError("graph edge connects incompatible node kinds")
        if any(member not in nodes for module in self.modules for member in module.members):
            raise ValueError("unknown graph module member")
        if any(dep.source_module not in modules or dep.target_module not in modules for dep in self.dependencies):
            raise ValueError("unknown functional module")
        return self
