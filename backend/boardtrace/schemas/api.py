"""REST input and output bodies. Endpoints and transaction behavior are specified separately."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, StrictBool, StringConstraints, model_validator

from .common import (
    Code, DataMode, Digest, HostSeconds, Identifier, Instrument, ManualResume, Message, PositiveRevision,
    Revision, Risk, Seconds, Text, UtcTime, WireModel, json_integer,
)
from .eda import Artifact, PcbLocation, Rule, SourceCitation
from .planning import StagePlan, VisualReference
from .workflow import AnalysisResult, Claim, EvidenceSnapshot, ProjectBinding, SessionView, StoredEvent, WaitState


ErrorCode = Literal[
    "INVALID_REQUEST", "VERSION_MISMATCH", "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND",
    "STALE_PLAN", "STALE_DRAFT", "STALE_SESSION", "STALE_PROJECT", "INVALID_TRANSITION", "SAFETY_BLOCKED",
    "SUBMISSION_CONFLICT", "IDEMPOTENCY_CONFLICT", "FEEDBACK_IN_PROGRESS", "WAIT_ALREADY_ACTIVE",
    "EVENT_ALREADY_CLAIMED", "CLAIM_EXPIRED", "ANALYSIS_ALREADY_COMMITTED",
    "EDA_NOT_AVAILABLE", "EDA_PARTIAL_DATA", "MCP_TIMEOUT", "NOT_SUPPORTED",
    "PAYLOAD_TOO_LARGE", "UNSUPPORTED_MEDIA_TYPE", "SERVICE_UNAVAILABLE", "INTERNAL_ERROR",
]


class ErrorDetail(WireModel):
    field: Text | None = None
    reason: Text


class Error(Message):
    code: ErrorCode
    message: Text
    retryable: StrictBool
    details: list[ErrorDetail]
    current_revision: Revision | None


class Health(Message):
    service: Literal["boardtrace"]
    service_version: Text
    status: Literal["ready", "degraded", "starting"]
    server_now: UtcTime


class CreateSession(Message):
    request_id: Identifier
    user_request: Text
    data_mode: DataMode


WorkspaceUrl = Annotated[str, StringConstraints(pattern=r"^/workspace/[0-9a-f-]{36}$", min_length=47, max_length=47)]


class CreatedSession(Message):
    session: SessionView
    workspace_url: WorkspaceUrl

    @model_validator(mode="after")
    def linked_session(self) -> Self:
        if self.workspace_url != f"/workspace/{self.session.session_id}":
            raise ValueError("workspace URL belongs to another session")
        return self


Cursor = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,256}$", max_length=256)]


class SessionPage(Message):
    items: list[SessionView]
    next_cursor: Cursor | None


class HistoryPage(Message):
    items: list[StagePlan | EvidenceSnapshot | StoredEvent | AnalysisResult | Artifact]
    next_cursor: Cursor | None
    session_revision: Revision


class Mutation(Message):
    request_id: Identifier
    expected_session_revision: Revision


class ImportProject(Mutation):
    source: Literal["authorized_copy", "uploaded_export"]
    authorization_id: Identifier | None
    artifact_id: Identifier | None
    confirmed_board_revision: Text

    @model_validator(mode="after")
    def authorized_source(self) -> Self:
        if self.source == "authorized_copy":
            valid = self.authorization_id is not None and self.artifact_id is None
        else:
            valid = self.artifact_id is not None and self.authorization_id is None
        if not valid:
            raise ValueError("choose the opaque authorization or upload ID for the selected source")
        return self


class ImportedProject(Message):
    project: ProjectBinding
    session_revision: PositiveRevision


class CaptureRequest(Mutation):
    authorization_id: Identifier
    capabilities: list[Literal["schematic", "netlist", "bom", "pcb", "locations"]]


class LocationResult(Message):
    snapshot_id: Identifier
    project_revision: Digest
    data_mode: DataMode
    locations: list[PcbLocation]
    visuals: list[VisualReference]
    warnings: list[Text]

    @model_validator(mode="after")
    def visual_revision(self) -> Self:
        if any(ref.project_revision != self.project_revision for ref in self.visuals):
            raise ValueError("visual reference and location revisions must agree")
        return self


class GraphQuery(Message):
    snapshot_id: Identifier
    project_revision: Digest
    query: Literal["topology", "neighborhood", "modules"]
    focus: Code | None = None
    depth: Annotated[int, Field(ge=1, le=8), BeforeValidator(json_integer)] = 1


class KnowledgeQuery(Message):
    query: Text
    tags: list[Code]
    module: Code | None = None
    available_instruments: list[Instrument]
    max_risk: Risk | None = None
    data_mode: DataMode


class KnowledgeResult(Message):
    rules: list[Rule]
    sources: list[SourceCitation]

    @model_validator(mode="after")
    def linked_sources(self) -> Self:
        sources = {source.source_id: source for source in self.sources}
        if len(sources) != len(self.sources) or len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("duplicate source or rule ID")
        for rule in self.rules:
            if any(source not in sources for source in rule.source_ids):
                raise ValueError("rule references missing source")
            if rule.review_state == "verified_source" and any(
                sources[source].review_state != "verified_source" for source in rule.source_ids
            ):
                raise ValueError("verified rule references unverified source")
        return self


class PublishPlan(Mutation):
    plan: StagePlan


class PublishedPlan(Message):
    plan: StagePlan
    session_revision: PositiveRevision
    workspace_url: WorkspaceUrl

    @model_validator(mode="after")
    def linked_session(self) -> Self:
        if self.workspace_url != f"/workspace/{self.plan.session_id}":
            raise ValueError("workspace URL belongs to another session")
        return self


class AttachmentRequest(Message):
    request_id: Identifier
    project_revision: Digest | None


class PendingFeedback(Message):
    items: list[StoredEvent]
    next_cursor: Cursor | None
    manual_resume_required: ManualResume
    resume_hint: Text | None

    @model_validator(mode="after")
    def manual_recovery(self) -> Self:
        if self.manual_resume_required == ManualResume.YES and self.resume_hint is None:
            raise ValueError("manual recovery requires a resume hint")
        return self


class WaitRequest(Message):
    wait_id: Identifier
    owner_instance: Identifier
    desired_wait_sec: Seconds
    host_timeout_sec: HostSeconds | None
    host_timeout_source: Literal["installer_verified", "project_verified", "measured", "unknown"]

    @model_validator(mode="after")
    def timeout_origin(self) -> Self:
        if (self.host_timeout_sec is None) != (self.host_timeout_source == "unknown"):
            raise ValueError("host timeout and source must agree")
        return self


class ClaimRequest(Message):
    request_id: Identifier
    event_id: Identifier
    owner_instance: Identifier


class ClaimGrant(Message):
    claim: Claim
    event: StoredEvent
    evidence: EvidenceSnapshot

    @model_validator(mode="after")
    def claim_context(self) -> Self:
        if (self.claim.event_id != self.event.event_id or self.evidence.event_id != self.event.event_id
                or self.evidence.evidence_snapshot_id != self.event.evidence_snapshot_id
                or self.claim.session_id != self.event.feedback.session_id
                or self.evidence.submitted != self.event.feedback):
            raise ValueError("claim grant combines unrelated event and evidence")
        return self


class WaitResult(Message):
    outcome: Literal["event", "timeout", "cancelled", "manual_required"]
    wait: WaitState
    grant: ClaimGrant | None
    manual_resume_required: ManualResume
    resume_hint: Text | None

    @model_validator(mode="after")
    def outcome_grant(self) -> Self:
        if (self.outcome == "event") != (self.grant is not None):
            raise ValueError("only event outcome can grant a claim")
        if self.outcome == "timeout" and self.wait.state != "WAIT_EXPIRED":
            raise ValueError("timeout requires an expired wait")
        if self.manual_resume_required == ManualResume.YES and self.resume_hint is None:
            raise ValueError("manual recovery requires a resume hint")
        return self


class ClaimAction(Message):
    request_id: Identifier
    event_id: Identifier
    claim_id: Identifier
    owner_instance: Identifier
    expected_lease_revision: PositiveRevision


class ReleaseClaim(ClaimAction):
    reason: Literal["cancelled", "failed", "user_requested"]


class CommittedAnalysis(Message):
    analysis_id: Identifier
    event_id: Identifier
    session_revision: PositiveRevision
    committed_at: UtcTime
    published_plan_version: PositiveRevision | None


class SnapshotChanged(Message):
    session_id: Identifier
    session_revision: Revision


class ReportRequest(Message):
    request_id: Identifier
    session_revision: Revision


class ReportResult(Message):
    report_id: Identifier
    session_id: Identifier
    session_revision: Revision
    markdown_artifact_id: Identifier
    json_artifact_id: Identifier
    data_mode: DataMode


class PauseRequest(Mutation):
    action: Literal["pause", "resume"]
    reason: Text
    safety_review_id: Identifier | None = None
