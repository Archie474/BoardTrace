"""Additive 1.0 models for context-aware search and deterministic calculations."""

from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from .api import KnowledgeQuery, KnowledgeResult
from .common import Code, DataMode, Finite, Message, PowerState, Text, WireModel
from .eda import SourceCitation, TestTemplate


class AnalogTopology(WireModel):
    device: Literal["opamp", "comparator"] | None = None
    feedback: Literal["negative", "positive"] | None = None
    noninverting_input: Literal["signal", "reference", "weighted_signal", "positive_feedback_divider"] | None = None
    inverting_input: Literal["reference_divider", "voltage_sum", "output_direct", "current_sum", "signal"] | None = None


class KnowledgeContextQuery(KnowledgeQuery):
    part_number: Code | None = None
    net: Text | None = None
    pin_role: Literal["power", "ground", "input", "output", "bidirectional", "passive", "unknown"] | None = None
    power_state: PowerState = PowerState.UNKNOWN
    operating_mode: Code | None = None
    topology: AnalogTopology | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=12)] = 8


class TemplateMatch(TestTemplate):
    purpose: Text
    expected_evidence: Text
    status: Literal["context_matches", "blocked", "unknown", "review_required"]
    reasons: list[Text]


class FailureAssessment(WireModel):
    mode: Code
    system_effect: Text
    evidence: Text
    exclusion: Text
    severity: Literal["low", "medium", "high", "context_dependent"]
    detectability: Literal["direct", "indirect", "context_dependent"]
    occurrence: Literal["unknown"]


class KnowledgeMatch(WireModel):
    rule_id: Code
    normal_mechanism: Text
    failure_assessments: list[FailureAssessment]
    matched_on: list[Text]
    applicability: Literal["candidate", "needs_confirmation"]
    unresolved: list[Code]
    templates: list[TemplateMatch]


class KnowledgeContextResult(KnowledgeResult):
    matches: list[KnowledgeMatch]
    warnings: list[Text]
    truncated: StrictBool

    @model_validator(mode="after")
    def linked_matches(self):
        if [item.rule_id for item in self.matches] != [rule.rule_id for rule in self.rules]:
            raise ValueError("matches must correspond to the returned rules in order")
        return self


CalculatorId = Literal[
    "ohm_voltage", "resistor_power", "loaded_divider", "rc_lowpass", "noninv_gain_with_reference",
    "inverting_gain_with_reference", "voltage_follower", "transimpedance_dc", "matched_difference",
    "comparator_inverting_thresholds",
]


class Quantity(WireModel):
    value: Finite | None = Field(title="QuantityValue")
    unit: Literal["V", "mV", "uV", "A", "mA", "uA", "nA", "ohm", "kohm", "Mohm",
                  "F", "uF", "nF", "pF", "1"] = Field(title="QuantityUnit")
    tolerance_percent: Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)] | None = None


class VoltageWindow(WireModel):
    min_v: Finite
    max_v: Finite


class CalculationRequest(Message):
    calculator_id: CalculatorId
    data_mode: DataMode
    inputs: Annotated[dict[Code, Quantity], Field(max_length=12)]
    conditions: Annotated[dict[Code, StrictBool | None], Field(max_length=12)] = Field(default_factory=dict)
    common_mode_window: VoltageWindow | None = None
    output_window: VoltageWindow | None = None


class CalculatedValue(WireModel):
    value: Finite = Field(title="IdealValue")
    unit: Literal["V", "W", "s", "Hz", "1", "V/A"] = Field(title="CalculatedUnit")
    min_value: Finite | None
    max_value: Finite | None


class CalculationResult(Message):
    calculator_id: CalculatorId
    data_mode: DataMode
    status: Literal["calculated", "missing_input", "invalid_input"]
    applicability: Literal["conditions_met", "unknown", "outside_model"]
    values: dict[Code, CalculatedValue] = Field(title="CalculatedValues")
    issues: list[Text]
    sources: list[SourceCitation]
