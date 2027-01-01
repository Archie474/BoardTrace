"""Reserved wire contracts for separately authorized hardware capabilities."""

from typing import Annotated, Literal

from pydantic import Field

from .common import Code, DataMode, Digest, Finite, Identifier, Message, PositiveRevision, Revision, Text, UtcTime, WireModel
from .planning import TestPoint


class Capabilities(Message):
    serial_capture: Literal[False] = False
    firmware_project: Literal[False] = False


class SignalChannel(WireModel):
    channel: Code
    point: TestPoint
    minimum_v: Finite | None
    maximum_v: Finite | None


class SignalCapture(Message):
    capture_id: Identifier
    session_id: Identifier
    project_revision: Digest
    data_mode: DataMode
    channels: list[SignalChannel] = Field(min_length=1, max_length=32)
    sampling_rate_hz: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
    bandwidth_hz: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] | None
    captured_at: UtcTime
    samples_per_channel: PositiveRevision
    dropped_samples: Revision | None
    firmware_version: Text | None
    data_artifact_id: Identifier
    attachment_source: Literal["serial", "user_upload", "mock"]


class FirmwareProjectRef(Message):
    session_id: Identifier
    project_revision: Digest
    data_mode: DataMode
    authorization_id: Identifier
    language: Code | None
    entrypoint: Code | None
    mcu_part_number: Code | None
    version: Text | None
