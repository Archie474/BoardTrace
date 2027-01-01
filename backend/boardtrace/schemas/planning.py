"""Structured plans, inputs and safety declarations shared by Agent and UI."""

from graphlib import CycleError, TopologicalSorter
from typing import Literal, Self

from pydantic import Field as Constraint, StrictBool, model_validator

from .common import (
    CandidateState, Code, Digest, Finite, Identifier, Instrument, MappingStatus,
    PlanContext, PowerState, Priority, RequiredTrue, Risk, SafetyPrerequisite, Text, Unit,
    WireModel, require_unique,
)


class Candidate(WireModel):
    candidate_id: Identifier
    label: Text
    priority: Priority
    state: CandidateState
    rule_ids: list[Code]
    evidence_ids: list[Identifier]

    @model_validator(mode="after")
    def evidence_reference(self) -> Self:
        if self.state == "confirmed" and not self.evidence_ids:
            raise ValueError("confirmed candidate requires evidence")
        return self


class VisualOverlay(WireModel):
    coordinate_frame: Code
    side: Literal["top", "bottom", "inner", "schematic"]
    layer: Code | None
    # Affine transform from the design coordinate frame to image pixels.
    transform: tuple[Finite, Finite, Finite, Finite, Finite, Finite]
    point: tuple[Finite, Finite]


class VisualReference(WireModel):
    artifact_id: Identifier
    project_revision: Digest
    mapping_status: MappingStatus
    label: Text
    overlay: VisualOverlay | None = None

    @model_validator(mode="after")
    def verified_overlay(self) -> Self:
        if self.overlay is not None and self.mapping_status != "confirmed":
            raise ValueError("precise overlay requires confirmed mapping")
        return self


class TestPoint(WireModel):
    refdes: Text | None
    pin: Text | None
    net: Text | None
    reference_net: Text | None = None
    mapping_status: MappingStatus

    @model_validator(mode="after")
    def identified_point(self) -> Self:
        if self.mapping_status == "confirmed" and not (self.refdes or self.net):
            raise ValueError("confirmed test point requires refdes or net")
        return self


class Expected(WireModel):
    type: Literal["unknown", "qualitative", "range"]
    description: Text
    source_ids: list[Code]
    minimum: Finite | None = None
    maximum: Finite | None = None
    unit: Unit | None = None

    @model_validator(mode="after")
    def range_properties(self) -> Self:
        if self.type == "range":
            if self.minimum is None or self.maximum is None or self.unit is None or not self.source_ids:
                raise ValueError("quantitative range requires limits, unit and source")
            if self.minimum > self.maximum:
                raise ValueError("minimum exceeds maximum")
        elif any(value is not None for value in (self.minimum, self.maximum, self.unit)):
            raise ValueError("non-range expectation cannot carry numeric limits or unit")
        return self


FieldType = Literal["single_select", "multi_select", "number", "measurement", "text", "textarea",
                    "checkbox", "attachment", "readonly", "visual_reference"]


class Field(WireModel):
    field_id: Code
    label: Text
    type: FieldType
    required: StrictBool
    options: list[Text] | None = None
    unit: Unit | None = None
    help_text: Text | None = None

    @model_validator(mode="after")
    def input_configuration(self) -> Self:
        if self.type in {"single_select", "multi_select"}:
            if not self.options:
                raise ValueError("select field requires options")
            require_unique(self.options, "field option")
        elif self.options is not None:
            raise ValueError("options are only valid for select fields")
        if (self.type == "measurement") != (self.unit is not None):
            raise ValueError("measurement fields require a unit, other fields omit it")
        if self.required and self.type in {"readonly", "visual_reference"}:
            raise ValueError("display-only fields cannot require input")
        return self


TaskStatus = Literal["READY", "BLOCKED"]
TaskKind = Literal["questionnaire", "visual_inspection", "measurement", "functional_check"]
MeasurementKind = Literal["resistance", "continuity", "dc_voltage", "ac_voltage", "current",
                          "waveform", "frequency", "temperature", "other"]


class Task(WireModel):
    task_id: Identifier
    title: Text
    kind: TaskKind
    status: TaskStatus
    block_reason: Text | None = None
    candidate_ids: list[Identifier]
    required: StrictBool
    depends_on: list[Identifier]
    instrument: list[Instrument]
    instrument_setting: Text | None = None
    capability_status: Literal["available", "unknown", "unavailable", "not_implemented"]
    power_state: PowerState
    risk_level: Risk
    safety_prerequisites: list[SafetyPrerequisite]
    test_point: TestPoint | None
    measurement_kind: MeasurementKind | None = None
    conditions: list[Text]
    instructions: list[Text] = Constraint(min_length=1)
    expected: Expected
    input_fields: list[Field]
    visual_refs: list[VisualReference]
    on_abnormal: Text | None = None

    @model_validator(mode="after")
    def gates(self) -> Self:
        require_unique((field.field_id for field in self.input_fields), "field ID")
        if (self.status == "BLOCKED") != (self.block_reason is not None):
            raise ValueError("blocked tasks require a block reason")
        if self.kind == "measurement" and self.measurement_kind is None:
            raise ValueError("measurement kind is required")
        if self.kind != "measurement" and self.measurement_kind is not None:
            raise ValueError("measurement kind applies only to measurements")
        if self.status == "BLOCKED":
            return self
        if self.risk_level in {Risk.HIGH, Risk.UNKNOWN} or self.power_state == PowerState.UNKNOWN:
            raise ValueError("uncertain or high-risk task must be blocked")
        if self.kind == "questionnaire":
            if self.power_state != PowerState.NA:
                raise ValueError("questionnaire cannot request board power")
            return self
        if self.capability_status != "available" or not self.instrument:
            raise ValueError("ready physical task requires available instruments")
        if self.power_state == PowerState.OFF:
            required = {"DISCONNECTED", "STORED_ENERGY_SAFE"}
        elif self.power_state == PowerState.ON:
            required = {"BOARD_LIMITS_CONFIRMED", "CURRENT_LIMIT_SET", "REFERENCE_GROUND_CONFIRMED",
                        "INSTRUMENT_RATED", "USER_CONFIRMED_SAFE"}
            if self.expected.type == "unknown" and self.kind == "measurement":
                raise ValueError("powered measurement requires sourced expectations")
        else:
            raise ValueError("ready physical task requires a known power state")
        if not required.issubset(self.safety_prerequisites):
            raise ValueError("missing power safety prerequisites")
        if self.measurement_kind in {"resistance", "continuity"} and self.power_state != PowerState.OFF:
            raise ValueError("resistance and continuity require safe disconnection")
        if self.kind == "measurement":
            point = self.test_point
            if (point is None or point.mapping_status != "confirmed" or point.reference_net is None
                    or not self.conditions or self.instrument_setting is None):
                raise ValueError("ready measurement requires confirmed locators, conditions and settings")
            if self.expected.type != "unknown" and not self.expected.source_ids:
                raise ValueError("measurement expectation requires a source")
        return self


class SubmitPolicy(WireModel):
    allow_interim: StrictBool
    require_resolved_required_tasks: RequiredTrue


class StagePlan(PlanContext):
    phase: Literal["INTAKE", "DESIGN_REVIEW", "PHYSICAL_TEST", "REPAIR", "VERIFY", "REPORT"]
    title: Text
    summary: Text
    candidates: list[Candidate]
    tasks: list[Task] = Constraint(min_length=1)
    submit_policy: SubmitPolicy

    @model_validator(mode="after")
    def references(self) -> Self:
        task_ids = {task.task_id for task in self.tasks}
        candidates = {candidate.candidate_id for candidate in self.candidates}
        if len(task_ids) != len(self.tasks) or len(candidates) != len(self.candidates):
            raise ValueError("duplicate task or candidate ID")
        dependencies: dict[str, list[str]] = {}
        for task in self.tasks:
            require_unique(task.depends_on, "task dependency")
            if not set(task.depends_on) <= task_ids:
                raise ValueError("unknown task dependency")
            if not set(task.candidate_ids) <= candidates:
                raise ValueError("unknown candidate reference")
            if task.status == "READY" and task.kind != "questionnaire" and self.project_revision is None:
                raise ValueError("ready physical task requires a project revision")
            if any(ref.project_revision != self.project_revision for ref in task.visual_refs):
                raise ValueError("visual reference belongs to another project revision")
            dependencies[task.task_id] = task.depends_on
        try:
            TopologicalSorter(dependencies).prepare()
        except CycleError as exc:
            raise ValueError("cyclic task dependencies") from exc
        return self
