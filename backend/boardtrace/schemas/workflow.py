"""Session, evidence, feedback and analysis wire models."""

from datetime import datetime
from typing import Literal, Self

from pydantic import StrictBool, model_validator

from .common import (
    AnalysisStatus, CandidateState, Code, DataMode, Digest, EventStatus, EventType, FinishReason,
    Finite, Identifier, Instrument, ManualResume, Message, Phase, PlanContext, PositiveRevision,
    PowerState, Priority, RawText, Revision, RunState, SafetyPrerequisite, Seconds, Text, Unit, UtcTime, WaitStatus,
    WireModel, require_unique,
)
from .planning import Candidate, Field, StagePlan


class Measurement(WireModel):
    state: Literal["measured", "unknown"]
    value: Finite | None
    unit: Unit
    raw_text: RawText
    reason: Text | None = None

    @model_validator(mode="after")
    def measured_or_unknown(self) -> Self:
        if self.state == "measured" and self.value is None:
            raise ValueError("measured value cannot be null")
        if self.state == "unknown" and (self.value is not None or self.reason is None):
            raise ValueError("unknown measurement requires null and a reason")
        return self


FieldValue = Measurement | list[Text] | StrictBool | Finite | RawText | None
ResultStatus = Literal["unanswered", "normal", "abnormal", "unknown", "unavailable", "skipped", "blocked"]
UNRESOLVED_RESULTS = {"unknown", "unavailable", "skipped", "blocked"}


class ObservedConditions(WireModel):
    observed_at: UtcTime | None = None
    description: Text | None = None
    reference_net: Text | None = None
    instrument_setting: Text | None = None


class TaskResult(WireModel):
    task_id: Identifier
    status: ResultStatus
    values: dict[Code, FieldValue]
    reason: Text | None = None
    instrument: Instrument | None = None
    power_state: PowerState
    conditions: ObservedConditions | None = None
    attachment_ids: list[Identifier]
    confirmed_safety: list[SafetyPrerequisite] = []

    @model_validator(mode="after")
    def outcome_reason(self) -> Self:
        if self.status in UNRESOLVED_RESULTS and self.reason is None:
            raise ValueError("unresolved result requires a reason")
        require_unique(self.attachment_ids, "attachment ID")
        require_unique(self.confirmed_safety, "safety confirmation")
        return self


class Draft(PlanContext):
    draft_revision: Revision
    results: list[TaskResult]
    notes: RawText | None = None

    @model_validator(mode="after")
    def unique_results(self) -> Self:
        require_unique((result.task_id for result in self.results), "task result ID")
        return self


class FeedbackEvent(Message):
    session_id: Identifier
    stage_id: Identifier | None
    plan_version: PositiveRevision | None
    project_revision: Digest | None
    draft_revision: Revision | None
    data_mode: DataMode
    submission_id: Identifier
    event_type: EventType
    question: Text | None = None
    notes: Text | None = None
    results: list[TaskResult]

    @model_validator(mode="after")
    def event_shape(self) -> Self:
        require_unique((result.task_id for result in self.results), "task result ID")
        versions = (self.stage_id, self.plan_version, self.draft_revision)
        if any(value is None for value in versions) and any(value is not None for value in versions):
            raise ValueError("stage, plan and draft identifiers must be provided together")
        if self.event_type == EventType.SAFETY:
            if self.notes is None or self.results:
                raise ValueError("safety stop requires a description and no task results")
        elif any(value is None for value in versions):
            raise ValueError("ordinary feedback requires the current stage, plan and draft")
        if self.event_type == EventType.CONSULTATION and self.question is None:
            raise ValueError("interim consultation requires a question")
        return self


class WaitState(Message):
    state: WaitStatus
    server_now: UtcTime
    wait_id: Identifier | None = None
    started_at: UtcTime | None = None
    deadline_at: UtcTime | None = None
    effective_wait_sec: Seconds | None = None
    timeout_source: Literal["installer_verified", "project_verified", "measured", "conservative", "unknown"]

    @model_validator(mode="after")
    def clock_fields(self) -> Self:
        fields = (self.wait_id, self.started_at, self.deadline_at, self.effective_wait_sec)
        if self.state in {WaitStatus.ACTIVE, WaitStatus.EXPIRED}:
            if any(value is None for value in fields) or not self.effective_wait_sec:
                raise ValueError("active or expired wait requires a deadline and positive budget")
            if datetime.fromisoformat(self.started_at) >= datetime.fromisoformat(self.deadline_at):
                raise ValueError("wait deadline must be after start")
            if self.timeout_source == "unknown":
                raise ValueError("active wait must declare the source of its budget")
        elif any(value is not None for value in fields):
            raise ValueError("inactive or unknown wait cannot advertise a deadline")
        return self


class Receipt(Message):
    session_id: Identifier
    submission_id: Identifier
    event_id: Identifier
    evidence_snapshot_id: Identifier
    event_status: EventStatus
    analysis_status: AnalysisStatus
    session_revision: PositiveRevision
    saved_at: UtcTime
    data_mode: DataMode
    manual_resume_required: ManualResume
    resume_hint: Text | None = None

    @model_validator(mode="after")
    def service_ack(self) -> Self:
        if (self.analysis_status == AnalysisStatus.ANALYZING) != (self.event_status == EventStatus.PROCESSING):
            raise ValueError("analysis requires processing state")
        if (self.analysis_status == AnalysisStatus.DONE) != (self.event_status == EventStatus.DONE):
            raise ValueError("done analysis requires done event")
        if self.manual_resume_required == ManualResume.YES and self.resume_hint is None:
            raise ValueError("manual recovery requires a resume hint")
        return self


class EvidenceSnapshot(Message):
    evidence_snapshot_id: Identifier
    event_id: Identifier
    submitted: FeedbackEvent
    frozen_at: UtcTime
    content_digest: Digest


class StoredEvent(Message):
    event_id: Identifier
    feedback: FeedbackEvent
    evidence_snapshot_id: Identifier
    event_status: EventStatus
    sequence: PositiveRevision
    created_at: UtcTime


class Claim(Message):
    claim_id: Identifier
    session_id: Identifier
    event_id: Identifier
    owner_instance: Identifier
    lease_revision: PositiveRevision
    claimed_at: UtcTime
    expires_at: UtcTime
    status: Literal["CLAIMED", "PROCESSING", "EXPIRED", "RELEASED", "COMMITTED", "CANCELLED"]
    begin_ack_at: UtcTime | None = None

    @model_validator(mode="after")
    def lease_clock(self) -> Self:
        started = datetime.fromisoformat(self.claimed_at)
        expires = datetime.fromisoformat(self.expires_at)
        if started >= expires:
            raise ValueError("lease must expire after it is claimed")
        if self.status == "CLAIMED" and self.begin_ack_at is not None:
            raise ValueError("unstarted claim cannot carry begin acknowledgment")
        if self.status in {"PROCESSING", "COMMITTED"} and self.begin_ack_at is None:
            raise ValueError("processing claim requires begin acknowledgment")
        if self.begin_ack_at and not started <= datetime.fromisoformat(self.begin_ack_at) < expires:
            raise ValueError("begin acknowledgment outside claim interval")
        return self


class ProjectBinding(WireModel):
    name: Text
    project_revision: Digest
    snapshot_id: Identifier | None
    mode: Literal["eda_cli", "offline_copy", "user_export", "mock"]


class SessionView(Message):
    session_id: Identifier
    session_revision: Revision
    data_mode: DataMode
    phase: Phase
    run_state: RunState
    finish_reason: FinishReason | None = None
    project: ProjectBinding | None
    stage_id: Identifier | None
    plan_version: PositiveRevision | None
    wait: WaitState
    pending_event_id: Identifier | None
    analysis_status: AnalysisStatus
    begin_ack_at: UtcTime | None = None
    candidate_summary: list[Candidate]
    latest_advice: Text | None
    manual_resume_required: ManualResume
    resume_hint: Text | None = None

    @model_validator(mode="after")
    def session_status(self) -> Self:
        if (self.stage_id is None) != (self.plan_version is None):
            raise ValueError("session stage and plan version must be paired")
        if self.project and (self.project.mode == "mock") != (self.data_mode == "mock"):
            raise ValueError("project provenance differs from session mode")
        analyzing = self.run_state == RunState.ANALYZING
        if analyzing != (self.analysis_status == AnalysisStatus.ANALYZING):
            raise ValueError("run state and analysis status disagree")
        if analyzing and (self.begin_ack_at is None or self.pending_event_id is None):
            raise ValueError("analysis requires pending event and begin ack")
        finished = self.run_state == RunState.FINISHED
        if finished != (self.phase == Phase.DONE) or finished != (self.finish_reason is not None):
            raise ValueError("finished state, DONE phase and reason must agree")
        if self.manual_resume_required == ManualResume.YES and self.resume_hint is None:
            raise ValueError("manual recovery requires a resume hint")
        return self


class CandidateUpdate(WireModel):
    candidate_id: Identifier
    state: CandidateState
    priority: Priority
    supports: list[Identifier]
    contradicts: list[Identifier]
    reason: Text

    @model_validator(mode="after")
    def confirmation_support(self) -> Self:
        if self.state == "confirmed" and not self.supports:
            raise ValueError("confirmed update requires supporting evidence")
        return self


class AnalysisResult(Message):
    session_id: Identifier
    analysis_id: Identifier
    event_id: Identifier
    claim_id: Identifier
    owner_instance: Identifier
    based_on_plan_version: PositiveRevision | None
    based_on_project_revision: Digest | None
    data_mode: DataMode
    outcome: Literal["need_more_evidence", "advice_only", "continue", "propose_repair",
                     "verified", "unresolved", "safety_blocked"]
    candidate_updates: list[CandidateUpdate]
    advice: Text
    proposed_phase: Phase
    finish_reason: FinishReason | None = None
    next_plan: StagePlan | None
    report_updates: list[Text]
    safety_flags: list[Code]

    @model_validator(mode="after")
    def next_plan_binding(self) -> Self:
        require_unique((update.candidate_id for update in self.candidate_updates), "candidate update")
        if (self.proposed_phase == Phase.DONE) != (self.finish_reason is not None):
            raise ValueError("DONE proposal requires an explicit finish reason")
        if self.next_plan:
            plan = self.next_plan
            if (plan.session_id != self.session_id or plan.data_mode != self.data_mode
                    or plan.project_revision != self.based_on_project_revision
                    or plan.plan_version != (self.based_on_plan_version or 0) + 1
                    or plan.phase != self.proposed_phase):
                raise ValueError("next plan differs from analysis binding")
            if self.outcome == "safety_blocked":
                raise ValueError("safety-blocked result cannot publish a plan")
        return self


def validate_field_value(field: Field, value: FieldValue) -> bool:
    """Values already parsed by TaskResult are checked against the active field."""
    match field.type:
        case "single_select":
            return isinstance(value, str) and value in (field.options or [])
        case "multi_select":
            return (
                isinstance(value, list) and len(set(value)) == len(value)
                and set(value) <= set(field.options or [])
            )
        case "number":
            return type(value) in {int, float}
        case "measurement":
            return isinstance(value, Measurement) and value.unit == field.unit
        case "text" | "textarea":
            return isinstance(value, str)
        case "checkbox":
            return type(value) is bool
        case "attachment":
            return isinstance(value, list)
        case _:
            return False


def validate_feedback_against_plan(plan: StagePlan, feedback: FeedbackEvent) -> None:
    """Pure binding checks. The service owns revision, authorization and safety checks."""
    if feedback.session_id != plan.session_id or feedback.data_mode != plan.data_mode:
        raise ValueError("feedback session or provenance differs from plan")
    if feedback.event_type == EventType.SAFETY:
        return
    for key in ("stage_id", "plan_version", "project_revision"):
        if getattr(plan, key) != getattr(feedback, key):
            raise ValueError(f"feedback differs from plan {key}")
    stage = {
        EventType.INTAKE: Phase.INTAKE, EventType.REPAIR: Phase.REPAIR, EventType.VERIFY: Phase.VERIFY,
    }.get(feedback.event_type)
    if stage and plan.phase != stage:
        raise ValueError("event type does not match plan phase")
    interim = feedback.event_type == EventType.CONSULTATION
    if interim and not plan.submit_policy.allow_interim:
        raise ValueError("plan does not allow interim feedback")
    tasks = {task.task_id: task for task in plan.tasks}
    results = {result.task_id: result for result in feedback.results}
    if not results.keys() <= tasks.keys():
        raise ValueError("unknown result task")
    if not interim and any(
        task.required and (task.task_id not in results or results[task.task_id].status == "unanswered")
        for task in plan.tasks
    ):
        raise ValueError("required task is unresolved")
    for result in feedback.results:
        task = tasks[result.task_id]
        fields = {field.field_id: field for field in task.input_fields}
        measured = result.status in {"normal", "abnormal"}
        if measured and task.status != "READY":
            raise ValueError("blocked task cannot report a measurement")
        if measured and task.kind != "questionnaire":
            if result.instrument not in task.instrument or result.power_state != task.power_state:
                raise ValueError("reported settings do not match task")
            if not set(task.safety_prerequisites) <= set(result.confirmed_safety):
                raise ValueError("reported result lacks safety acknowledgments")
        for field_id, value in result.values.items():
            if field_id not in fields or not validate_field_value(fields[field_id], value):
                raise ValueError("field value does not match plan")
            if fields[field_id].type == "attachment" and not set(value) <= set(result.attachment_ids):
                raise ValueError("unregistered attachment field value")
        if measured:
            for field in fields.values():
                if field.required:
                    value = result.values.get(field.field_id)
                    if (value is None or (isinstance(value, Measurement) and value.state != "measured")
                            or (isinstance(value, str) and not value.strip()) or value == []):
                        raise ValueError("required input is missing or unknown")
