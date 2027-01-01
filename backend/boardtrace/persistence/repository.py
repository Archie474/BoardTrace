import json
import sqlite3
from typing import TypeVar

from pydantic import BaseModel

from ..domain.constraints import VERSION, Problem, canonical, not_found, utc
from ..schemas.api import ClaimGrant
from ..schemas.eda import Artifact, CircuitSnapshot
from ..schemas.planning import Candidate, StagePlan
from ..schemas.workflow import Claim, EvidenceSnapshot, FeedbackEvent, ProjectBinding, SessionView, StoredEvent, WaitState

Model = TypeVar("Model", bound=BaseModel)
ACTIVE_EVENT = "('QUEUED','CLAIMED','PROCESSING')"
ACTIVE_CLAIM = "('CLAIMED','PROCESSING')"


class Repository:
    def __init__(self, connection: sqlite3.Connection, now: float):
        self.db = connection
        self.now = now

    def session(self, sid: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if row is None:
            raise not_found()
        return row

    def plan(self, row: sqlite3.Row) -> StagePlan:
        item = self.db.execute(
            "SELECT payload FROM stage_plans WHERE session_id=? AND plan_version=?",
            (row["session_id"], row["current_plan"]),
        ).fetchone()
        if item is None:
            raise not_found()
        return StagePlan.model_validate_json(item["payload"])

    def circuit(self, sid: str, snapshot_id: str) -> CircuitSnapshot:
        row = self.db.execute(
            "SELECT payload FROM project_snapshots WHERE session_id=? AND snapshot_id=?", (sid, snapshot_id),
        ).fetchone()
        if row is None:
            raise not_found()
        return CircuitSnapshot.model_validate_json(row["payload"])

    def artifact(self, sid: str, artifact_id: str, *, content: bool = False) -> sqlite3.Row:
        sql = ("SELECT payload,content FROM artifacts" if content else "SELECT payload FROM artifacts")
        row = self.db.execute(sql + " WHERE session_id=? AND artifact_id=?", (sid, artifact_id)).fetchone()
        if row is None:
            raise not_found()
        return row

    def save_artifact(self, artifact: Artifact, content: bytes) -> None:
        self.db.execute("INSERT INTO artifacts VALUES (?,?,?,?)",
                        (artifact.artifact_id, artifact.session_id, canonical(artifact), content))

    def event(self, sid: str, event_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM feedback_events WHERE session_id=? AND event_id=?",
                              (sid, event_id)).fetchone()
        if row is None:
            raise not_found()
        return row

    def active_event(self, sid: str) -> sqlite3.Row | None:
        return self.db.execute(
            f"SELECT * FROM feedback_events WHERE session_id=? AND status IN {ACTIVE_EVENT}", (sid,),
        ).fetchone()

    def evidence(self, event_id: str) -> EvidenceSnapshot:
        row = self.db.execute("SELECT payload FROM evidence_snapshots WHERE event_id=?", (event_id,)).fetchone()
        return EvidenceSnapshot.model_validate_json(row["payload"])

    def stored_event(self, row: sqlite3.Row) -> StoredEvent:
        return StoredEvent(
            **VERSION, event_id=row["event_id"], feedback=FeedbackEvent.model_validate_json(row["payload"]),
            evidence_snapshot_id=self.evidence(row["event_id"]).evidence_snapshot_id, event_status=row["status"],
            sequence=row["sequence"], created_at=utc(row["created"]),
        )

    def active_claim(self, sid: str) -> sqlite3.Row | None:
        return self.db.execute(
            f"SELECT * FROM claims WHERE session_id=? AND status IN {ACTIVE_CLAIM}", (sid,),
        ).fetchone()

    def claim(self, sid: str, claim_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM claims WHERE session_id=? AND claim_id=?", (sid, claim_id)).fetchone()
        if row is None:
            raise not_found()
        return row

    @staticmethod
    def claim_view(row: sqlite3.Row) -> Claim:
        return Claim(
            **VERSION, claim_id=row["claim_id"], session_id=row["session_id"], event_id=row["event_id"],
            owner_instance=row["owner_instance"], lease_revision=row["lease_revision"], claimed_at=utc(row["claimed"]),
            expires_at=utc(row["expires"]), status=row["status"],
            begin_ack_at=utc(row["begun"]) if row["begun"] is not None else None,
        )

    def grant(self, claim: sqlite3.Row) -> ClaimGrant:
        event = self.event(claim["session_id"], claim["event_id"])
        return ClaimGrant(**VERSION, claim=self.claim_view(claim), event=self.stored_event(event),
                          evidence=self.evidence(event["event_id"]))

    def wait(self, sid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM waits WHERE session_id=? ORDER BY rowid DESC LIMIT 1", (sid,)).fetchone()

    def wait_view(self, row: sqlite3.Row | None, *, status: str | None = None) -> WaitState:
        state = status or (row["status"] if row else None)
        if row and state in {"active", "timeout"}:
            return WaitState(
                **VERSION, state="WAIT_ACTIVE" if state == "active" else "WAIT_EXPIRED", server_now=utc(self.now),
                wait_id=row["wait_id"], started_at=utc(row["started"]), deadline_at=utc(row["deadline"]),
                effective_wait_sec=row["budget"], timeout_source=row["source"],
            )
        return WaitState(**VERSION, state="WAIT_INACTIVE", server_now=utc(self.now), timeout_source="unknown")

    def candidate_list(self, sid: str) -> list[Candidate]:
        return [
            Candidate.model_validate_json(row["payload"])
            for row in self.db.execute("SELECT payload FROM candidates WHERE session_id=? ORDER BY rowid", (sid,))
        ]

    def view(self, row: sqlite3.Row) -> SessionView:
        sid = row["session_id"]
        binding = None
        if row["snapshot_id"] is not None:
            snapshot = self.circuit(sid, row["snapshot_id"])
            binding = ProjectBinding(name=snapshot.metadata.project_name, project_revision=snapshot.project_revision,
                                     snapshot_id=snapshot.snapshot_id, mode=snapshot.source)
        plan = self.plan(row) if row["current_plan"] is not None else None
        active = self.active_event(sid)
        claim = self.active_claim(sid)
        wait = self.wait_view(self.wait(sid))
        advice = row["advice"]
        resume, hint = "no", None
        analysis = "DONE" if advice and self.db.execute(
            "SELECT 1 FROM analyses WHERE session_id=?", (sid,)
        ).fetchone() else "NONE"
        pending = active["event_id"] if active else None
        if active:
            analysis = "ANALYZING" if active["status"] == "PROCESSING" else "NOT_STARTED"
            if active["status"] == "QUEUED":
                resume = "unknown" if wait.state == "WAIT_ACTIVE" else "yes"
                hint = recovery(sid, pending)
            elif active["status"] == "CLAIMED":
                resume, hint = "unknown", recovery(sid, pending)
        if row["run_state"] in {"PAUSED", "SAFETY_STOPPED"}:
            resume, hint = "no", None
        return SessionView(
            **VERSION, session_id=sid, session_revision=row["revision"], data_mode=row["data_mode"],
            phase=row["phase"], run_state=row["run_state"], finish_reason=row["finish_reason"], project=binding,
            stage_id=plan.stage_id if plan else None, plan_version=row["current_plan"], wait=wait,
            pending_event_id=pending, analysis_status=analysis, begin_ack_at=utc(claim["begun"])
            if claim and claim["begun"] is not None else None,
            candidate_summary=self.candidate_list(sid), latest_advice=advice,
            manual_resume_required=resume, resume_hint=hint,
        )

    def snapshot(self, sid: str, revision: int) -> SessionView:
        row = self.db.execute("SELECT payload FROM session_revisions WHERE session_id=? AND revision=?",
                              (sid, revision)).fetchone()
        if row is None:
            raise not_found()
        return SessionView.model_validate_json(row["payload"])

    def changed(self, sid: str, *, initial: bool = False) -> SessionView:
        if not initial:
            self.db.execute("UPDATE sessions SET revision=revision+1 WHERE session_id=?", (sid,))
        view = self.view(self.session(sid))
        self.db.execute("INSERT INTO session_revisions VALUES (?,?,?)", (sid, view.session_revision, canonical(view)))
        self.db.execute("INSERT INTO notifications(session_id, revision) VALUES (?,?)", (sid, view.session_revision))
        return view

    def history(self, sid: str, revision: int, kind: str, model: BaseModel) -> None:
        self.db.execute("INSERT INTO history_entries(session_id,revision,kind,payload) VALUES (?,?,?,?)",
                        (sid, revision, kind, canonical(model)))

    def replay(self, scope: str, subject: str, request_id: str, request: str, model: type[Model]) -> Model | None:
        row = self.db.execute("SELECT request,result FROM idempotency WHERE scope=? AND subject=? AND request_id=?",
                              (scope, subject, request_id)).fetchone()
        if row is None:
            return None
        if row["request"] != request:
            raise Problem(409, "IDEMPOTENCY_CONFLICT", "Request ID was used for a different payload")
        return model.model_validate_json(row["result"])

    def remember(self, scope: str, subject: str, request_id: str, request: str, result: BaseModel) -> None:
        self.db.execute("INSERT INTO idempotency VALUES (?,?,?,?,?)",
                        (scope, subject, request_id, request, canonical(result)))


def recovery(sid: str, event_id: str | None) -> str:
    if event_id is None:
        return f"$pcb-diagnosis 继续诊断会话 {sid}，先检查待处理反馈。"
    return f"$pcb-diagnosis 继续诊断会话 {sid}，处理反馈事件 {event_id}，先检查是否正在处理或已完成。"


def records(rows: list[sqlite3.Row]) -> list[dict]:
    return [json.loads(row["payload"]) for row in rows]
