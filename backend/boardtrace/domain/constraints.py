from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import uuid4

from pydantic import BaseModel

from ..schemas.api import Error, ErrorCode, ErrorDetail, WaitRequest
from ..schemas.common import EventType, Phase, RunState, SCHEMA_VERSION
from ..schemas.planning import StagePlan
from ..schemas.workflow import AnalysisResult, FeedbackEvent

VERSION = {"schema_version": SCHEMA_VERSION}


def new_id() -> str:
    return str(uuid4())


def utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical(value: BaseModel | dict | list) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(content: bytes) -> str:
    return "sha256:" + sha256(content).hexdigest()


class Problem(Exception):
    def __init__(self, status: int, code: ErrorCode, message: str, *, revision: int | None = None,
                 retryable: bool = False, details: list[ErrorDetail] | None = None):
        super().__init__(code)
        self.status = status
        self.error = Error(
            **VERSION, code=code, message=message, retryable=retryable,
            details=details or [], current_revision=revision,
        )


def not_found() -> Problem:
    return Problem(404, "NOT_FOUND", "Resource not found")


def safety(message: str = "Session requires user safety review") -> Problem:
    return Problem(412, "SAFETY_BLOCKED", message)


def transition(message: str) -> Problem:
    return Problem(409, "INVALID_TRANSITION", message)


def ensure_unlocked(run_state: str) -> None:
    if run_state == RunState.SAFETY_STOPPED:
        raise safety()
    if run_state in {RunState.PAUSED, RunState.FINISHED}:
        raise transition("Session is paused or finished")


def wait_budget(request: WaitRequest, conservative: float, ceiling: float, margin: float) -> tuple[float, str]:
    if request.host_timeout_sec is None:
        return min(request.desired_wait_sec, conservative), "conservative"
    return max(0, min(request.desired_wait_sec, ceiling, request.host_timeout_sec - margin)), request.host_timeout_source


ALLOWED_PHASES = {
    Phase.INTAKE: {Phase.DESIGN_REVIEW},
    Phase.DESIGN_REVIEW: {Phase.PHYSICAL_TEST, Phase.REPAIR},
    Phase.PHYSICAL_TEST: {Phase.DESIGN_REVIEW, Phase.REPAIR, Phase.VERIFY, Phase.REPORT},
    Phase.REPAIR: {Phase.DESIGN_REVIEW, Phase.PHYSICAL_TEST, Phase.VERIFY},
    Phase.VERIFY: {Phase.DESIGN_REVIEW, Phase.PHYSICAL_TEST, Phase.REPAIR, Phase.REPORT},
    Phase.REPORT: {Phase.DESIGN_REVIEW, Phase.PHYSICAL_TEST, Phase.VERIFY},
}


def check_analysis_transition(phase: str, feedback: FeedbackEvent, result: AnalysisResult) -> None:
    target = result.proposed_phase
    if feedback.event_type == EventType.CONSULTATION:
        if target != phase or (result.next_plan and result.next_plan.stage_id != feedback.stage_id):
            raise transition("Interim consultation remains in its original phase and stage")
    if result.outcome == "safety_blocked" and target != phase:
        raise transition("Safety lock cannot advance the phase")
    if target == Phase.DONE:
        if result.finish_reason == "RESOLVED":
            if feedback.event_type != EventType.VERIFY or result.outcome != "verified" or not feedback.results:
                raise transition("A resolved finish requires actual verification feedback")
            if any(item.status != "normal" for item in feedback.results):
                raise transition("Incomplete or abnormal verification cannot resolve the case")
        elif result.outcome != "unresolved":
            raise transition("An unresolved or user-stopped finish must preserve uncertainty")
    elif target != phase and target not in ALLOWED_PHASES.get(phase, set()):
        raise transition("The proposed phase transition is unavailable")


def apply_plan_guards(plan: StagePlan, available: set[str]) -> StagePlan:
    """The service owns capability and dependency gates, independently of agent prose."""
    blocked: dict[str, str] = {}
    for task in plan.tasks:
        if task.status == "BLOCKED":
            blocked[task.task_id] = task.block_reason
        elif task.kind != "questionnaire":
            if plan.data_mode == "real":
                blocked[task.task_id] = "真实工程定位与安全能力尚未由本地适配器验证"
            elif "serial" in task.instrument:
                blocked[task.task_id] = "串口适配器尚未实现"
            elif not set(task.instrument) <= available | {"visual"}:
                blocked[task.task_id] = "所需仪器尚未经用户确认"
    downstream: dict[str, list[str]] = {}
    for task in plan.tasks:
        for before in task.depends_on:
            downstream.setdefault(before, []).append(task.task_id)
    queue = list(blocked)
    for before in queue:
        for task_id in downstream.get(before, []):
            if task_id not in blocked:
                blocked[task_id] = "前置任务受阻"
                queue.append(task_id)
    if not blocked:
        return plan
    payload = plan.model_dump(mode="json")
    for task in payload["tasks"]:
        if task["task_id"] in blocked:
            task.update(status="BLOCKED", block_reason=blocked[task["task_id"]])
    return StagePlan.model_validate(payload)
