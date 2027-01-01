"""Shared primitives and enums for the strict JSON wire format."""

from datetime import datetime
from enum import StrEnum
from math import isfinite
from collections.abc import Iterable
from typing import Annotated, Literal, get_args

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from pydantic.json_schema import WithJsonSchema

SchemaVersion = Literal["1.0"]
SCHEMA_VERSION = get_args(SchemaVersion)[0]
MAX_SAFE_INT = 9_007_199_254_740_991
UTC_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,6})?Z$"


def check_utc(value: str) -> str:
    datetime.fromisoformat(value)
    return value


def json_integer(value: object) -> object:
    if isinstance(value, float) and isfinite(value) and value.is_integer():
        return int(value)
    if type(value) is not int:
        raise ValueError("expected a JSON integer")
    return value


def literal_true(value: object) -> object:
    if value is not True:
        raise ValueError("expected JSON true")
    return value


Identifier = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", min_length=36, max_length=36)]
Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$", min_length=71, max_length=71)]
Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$", max_length=96)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=8000, pattern=r"\S")]
RawText = Annotated[str, StringConstraints(max_length=8000)]
UtcTime = Annotated[str, StringConstraints(pattern=UTC_PATTERN), AfterValidator(check_utc),
                    WithJsonSchema({"type": "string", "format": "date-time", "pattern": UTC_PATTERN})]
Revision = Annotated[int, Field(ge=0, le=MAX_SAFE_INT), BeforeValidator(json_integer)]
PositiveRevision = Annotated[int, Field(ge=1, le=MAX_SAFE_INT), BeforeValidator(json_integer)]
Finite = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Seconds = Annotated[float, Field(strict=True, ge=0, le=90, allow_inf_nan=False)]
HostSeconds = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
RequiredTrue = Annotated[Literal[True], BeforeValidator(literal_true)]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_max_length=8000)


class Message(WireModel):
    schema_version: SchemaVersion


class Phase(StrEnum):
    INTAKE = "INTAKE"
    DESIGN_REVIEW = "DESIGN_REVIEW"
    PHYSICAL_TEST = "PHYSICAL_TEST"
    REPAIR = "REPAIR"
    VERIFY = "VERIFY"
    REPORT = "REPORT"
    DONE = "DONE"


class RunState(StrEnum):
    PLANNING = "PLANNING"
    AWAITING_USER = "AWAITING_USER"
    FEEDBACK_QUEUED = "FEEDBACK_QUEUED"
    ANALYZING = "ANALYZING"
    PAUSED = "PAUSED"
    SAFETY_STOPPED = "SAFETY_STOPPED"
    FINISHED = "FINISHED"


class WaitStatus(StrEnum):
    ACTIVE = "WAIT_ACTIVE"
    EXPIRED = "WAIT_EXPIRED"
    UNKNOWN = "WAIT_UNKNOWN"
    INACTIVE = "WAIT_INACTIVE"


class ManualResume(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class AnalysisStatus(StrEnum):
    NONE = "NONE"
    NOT_STARTED = "NOT_STARTED"
    ANALYZING = "ANALYZING"
    DONE = "DONE"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class EventStatus(StrEnum):
    QUEUED = "QUEUED"
    CLAIMED = "CLAIMED"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class EventType(StrEnum):
    INTAKE = "intake_submission"
    CONSULTATION = "interim_consultation"
    STAGE = "stage_submission"
    REPAIR = "repair_feedback"
    VERIFY = "verification_feedback"
    SAFETY = "safety_stop"


class PowerState(StrEnum):
    NA = "NOT_APPLICABLE"
    OFF = "OFF_AND_SAFE"
    ON = "ON_CURRENT_LIMITED"
    UNKNOWN = "UNKNOWN"


class Risk(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    UNKNOWN = "UNKNOWN"


class Unit(StrEnum):
    VOLT = "V"
    MILLIVOLT = "mV"
    MICROVOLT = "uV"
    AMPERE = "A"
    MILLIAMPERE = "mA"
    MICROAMPERE = "uA"
    OHM = "ohm"
    KILOOHM = "kohm"
    MEGAOHM = "Mohm"
    FARAD = "F"
    MICROFARAD = "uF"
    NANOFARAD = "nF"
    PICOFARAD = "pF"
    HERTZ = "Hz"
    KILOHERTZ = "kHz"
    MEGAHERTZ = "MHz"
    SECOND = "s"
    MILLISECOND = "ms"
    MICROSECOND = "us"
    CELSIUS = "degC"
    PERCENT = "%"
    RATIO = "1"


DataMode = Literal["mock", "real"]
MappingStatus = Literal["confirmed", "unknown", "ambiguous", "inaccessible"]
Priority = Literal["high", "medium", "low"]
CandidateState = Literal["suspected", "supported", "weakened", "excluded", "confirmed", "unresolved"]
Instrument = Literal["visual", "multimeter", "bench_supply", "oscilloscope", "logic_analyzer",
                     "function_generator", "thermal_probe", "serial"]
SafetyPrerequisite = Literal["DISCONNECTED", "STORED_ENERGY_SAFE", "BOARD_LIMITS_CONFIRMED",
                             "CURRENT_LIMIT_SET", "REFERENCE_GROUND_CONFIRMED", "INSTRUMENT_RATED",
                             "USER_CONFIRMED_SAFE"]
FinishReason = Literal["RESOLVED", "UNRESOLVED", "USER_STOPPED"]


class PlanContext(Message):
    session_id: Identifier
    stage_id: Identifier
    plan_version: PositiveRevision
    project_revision: Digest | None
    data_mode: DataMode


def require_unique(values: Iterable[str], label: str) -> None:
    items = tuple(values)
    if len(set(items)) != len(items):
        raise ValueError(f"duplicate {label}")
