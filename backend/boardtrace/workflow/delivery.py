from dataclasses import dataclass
from time import monotonic
from typing import get_args

from ..domain.constraints import (
    VERSION, Problem, canonical, check_analysis_transition, ensure_unlocked, new_id, not_found,
    transition, utc, wait_budget,
)
from ..persistence.repository import ACTIVE_CLAIM, Repository
from ..reports.render import report_for
from ..schemas.api import (
    ClaimAction, ClaimGrant, ClaimRequest, CommittedAnalysis, ReleaseClaim, ReportRequest, ReportResult,
    WaitRequest, WaitResult,
)
from ..schemas.common import EventType, Instrument
from ..schemas.local import UserReviewRequest
from ..schemas.workflow import AnalysisResult, Claim, FeedbackEvent, Measurement
from .sessions import Workflow, stale, stop_wait


@dataclass(frozen=True)
class ActiveWait:
    wait_id: str
    monotonic_deadline: float


def expire_claims(repo: Repository, *, startup: bool = False, sid: str | None = None) -> None:
    clauses = [f"status IN {ACTIVE_CLAIM}"]
    params = []
    if not startup:
        clauses.append("expires<=?")
        params.append(repo.now)
    if sid is not None:
        clauses.append("session_id=?")
        params.append(sid)
    rows = repo.db.execute("SELECT * FROM claims WHERE " + " AND ".join(clauses), params).fetchall()
    for claim in rows:
        sid = claim["session_id"]
        status = "EXPIRED" if claim["expires"] <= repo.now else "RELEASED"
        repo.db.execute("UPDATE claims SET status=? WHERE claim_id=?", (status, claim["claim_id"]))
        repo.db.execute("UPDATE feedback_events SET status='QUEUED' WHERE event_id=?", (claim["event_id"],))
        repo.db.execute("UPDATE sessions SET run_state='FEEDBACK_QUEUED' WHERE session_id=?", (sid,))
        repo.changed(sid)


class Delivery:
    def __init__(self, workflow: Workflow):
        self.workflow = workflow
        self.settings = workflow.settings

    def reconcile(self, *, startup: bool = False) -> None:
        with self.workflow.transaction(write=True) as repo:
            expire_claims(repo, startup=startup)
            if startup:
                for wait in repo.db.execute("SELECT * FROM waits WHERE status='active'").fetchall():
                    stop_wait(repo, wait, "timeout" if wait["deadline"] <= repo.now else "cancelled")
                    repo.changed(wait["session_id"])

    @staticmethod
    def _claim_error(row) -> Problem:
        return stale("CLAIM_EXPIRED", row, "Claim expired or released; recover the same event")

    def _create_claim(self, repo: Repository, row, event, owner: str) -> ClaimGrant:
        if event["status"] != "QUEUED":
            if event["status"] in {"CLAIMED", "PROCESSING"}:
                raise stale("EVENT_ALREADY_CLAIMED", row, "Event has a current claim")
            raise transition("Event is already closed")
        feedback = FeedbackEvent.model_validate_json(event["payload"])
        if feedback.plan_version != row["current_plan"]:
            raise stale("STALE_PLAN", row, "Event refers to an inactive plan")
        if feedback.project_revision != row["project_revision"]:
            raise stale("STALE_PROJECT", row, "Event refers to an inactive project")
        claim_id = new_id()
        repo.db.execute(
            """INSERT INTO claims(claim_id,session_id,event_id,owner_instance,status,claimed,expires)
               VALUES (?,?,?,?,'CLAIMED',?,?)""",
            (claim_id, row["session_id"], event["event_id"], owner, repo.now, repo.now + self.settings.claim_sec),
        )
        repo.db.execute("UPDATE feedback_events SET status='CLAIMED' WHERE event_id=?", (event["event_id"],))
        return repo.grant(repo.claim(row["session_id"], claim_id))

    def claim(self, sid: str, body: ClaimRequest) -> ClaimGrant:
        scope, request = f"claim:{sid}", canonical(body)
        with self.workflow.transaction(write=True) as repo:
            row = repo.session(sid)
            ensure_unlocked(row["run_state"])
            expire_claims(repo, sid=sid)
            row = repo.session(sid)
            replay = repo.replay(scope, body.owner_instance, body.request_id, request, ClaimGrant)
            if replay:
                claim = repo.claim(sid, replay.claim.claim_id)
                if claim["status"] not in {"CLAIMED", "PROCESSING"} or claim["expires"] <= repo.now:
                    raise self._claim_error(row)
                return replay
            grant = self._create_claim(repo, row, repo.event(sid, body.event_id), body.owner_instance)
            wait = repo.wait(sid)
            if wait and wait["status"] == "active":
                stop_wait(repo, wait, "cancelled", manual=False)
            repo.changed(sid)
            repo.remember(scope, body.owner_instance, body.request_id, request, grant)
            return grant

    def _load_claim(self, repo: Repository, row, action: ClaimAction | AnalysisResult) -> tuple:
        claim = repo.claim(row["session_id"], action.claim_id)
        if claim["event_id"] != action.event_id or claim["owner_instance"] != action.owner_instance:
            raise not_found()
        if claim["status"] not in {"CLAIMED", "PROCESSING"} or claim["expires"] <= repo.now:
            raise self._claim_error(row)
        event = repo.event(row["session_id"], action.event_id)
        feedback = FeedbackEvent.model_validate_json(event["payload"])
        if feedback.plan_version != row["current_plan"]:
            raise stale("STALE_PLAN", row, "Claim was based on an older plan")
        if feedback.project_revision != row["project_revision"]:
            raise stale("STALE_PROJECT", row, "Claim was based on an older project")
        return claim, feedback

    def action(self, sid: str, body: ClaimAction | ReleaseClaim, operation: str) -> Claim:
        scope, request = f"{operation}:{sid}", canonical(body)
        with self.workflow.transaction(write=True) as repo:
            row = repo.session(sid)
            previous = repo.replay(scope, body.owner_instance, body.request_id, request, Claim)
            if previous and operation == "release":
                return previous
            ensure_unlocked(row["run_state"])
            claim, _ = self._load_claim(repo, row, body)
            if previous:
                return previous
            if operation == "begin" and claim["begin_receipt"] is not None:
                result = Claim.model_validate_json(claim["begin_receipt"])
                repo.remember(scope, body.owner_instance, body.request_id, request, result)
                return result
            if body.expected_lease_revision != claim["lease_revision"]:
                raise transition("Lease revision changed")
            if operation in {"begin", "renew"}:
                if operation == "renew" and claim["status"] != "PROCESSING":
                    raise transition("Begin analysis before renewing a claim")
                expires = min(claim["claimed"] + self.settings.lease_limit_sec,
                              max(claim["expires"], repo.now + self.settings.analysis_sec))
                if operation == "renew" and expires <= claim["expires"]:
                    raise transition("Lease has reached its renewal limit")
                repo.db.execute(
                    """UPDATE claims SET status='PROCESSING',begun=COALESCE(begun,?),expires=?,
                       lease_revision=lease_revision+1 WHERE claim_id=?""", (repo.now, expires, body.claim_id),
                )
                repo.db.execute("UPDATE feedback_events SET status='PROCESSING' WHERE event_id=?", (body.event_id,))
                repo.db.execute("UPDATE sessions SET run_state='ANALYZING' WHERE session_id=?", (sid,))
            else:
                repo.db.execute("UPDATE claims SET status='RELEASED',lease_revision=lease_revision+1 WHERE claim_id=?",
                                (body.claim_id,))
                repo.db.execute("UPDATE feedback_events SET status='QUEUED' WHERE event_id=?", (body.event_id,))
                repo.db.execute("UPDATE sessions SET run_state='FEEDBACK_QUEUED' WHERE session_id=?", (sid,))
            result = repo.claim_view(repo.claim(sid, body.claim_id))
            if operation == "begin":
                repo.db.execute("UPDATE claims SET begin_receipt=? WHERE claim_id=?", (canonical(result), body.claim_id))
            repo.changed(sid)
            repo.remember(scope, body.owner_instance, body.request_id, request, result)
            return result

    def start_wait(self, sid: str, body: WaitRequest) -> ActiveWait | WaitResult:
        request = canonical(body)
        with self.workflow.transaction(write=True) as repo:
            row = repo.session(sid)
            existing = repo.db.execute("SELECT * FROM waits WHERE wait_id=?", (body.wait_id,)).fetchone()
            if existing:
                if existing["session_id"] != sid:
                    raise not_found()
                if request != existing["request"]:
                    raise stale("IDEMPOTENCY_CONFLICT", row, "Wait ID used for different parameters")
                if existing["result"]:
                    return WaitResult.model_validate_json(existing["result"])
                raise stale("WAIT_ALREADY_ACTIVE", row, "Request already has an active wait")
            ensure_unlocked(row["run_state"])
            latest = repo.wait(sid)
            if latest and latest["status"] == "active":
                raise stale("WAIT_ALREADY_ACTIVE", row, "Session already has an active wait")
            budget, source = wait_budget(
                body, self.settings.wait_default_sec, self.settings.wait_limit_sec, self.settings.host_margin_sec,
            )
            if utc(repo.now + budget) == utc(repo.now):
                budget = 0
            deadline = monotonic() + budget
            repo.db.execute(
                """INSERT INTO waits(wait_id,session_id,request,status,started,deadline,budget,source)
                   VALUES (?,?,?,'active',?,?,?,?)""",
                (body.wait_id, sid, request, repo.now, repo.now + budget if budget else None, budget, source),
            )
            result = ActiveWait(body.wait_id, deadline)
            if not budget:
                result = stop_wait(repo, repo.wait(sid), "manual_required")
            repo.changed(sid)
            return result

    def step_wait(self, sid: str, active: ActiveWait, *, cancel: bool = False) -> WaitResult | None:
        with self.workflow.transaction(write=True) as repo:
            wait = repo.db.execute("SELECT * FROM waits WHERE wait_id=? AND session_id=?",
                                   (active.wait_id, sid)).fetchone()
            if wait is None:
                raise not_found()
            if wait["result"]:
                return WaitResult.model_validate_json(wait["result"])
            row = repo.session(sid)
            if cancel:
                result = stop_wait(repo, wait, "cancelled")
            elif monotonic() >= active.monotonic_deadline:
                result = stop_wait(repo, wait, "timeout")
            else:
                expire_claims(repo, sid=sid)
                event = repo.active_event(sid)
                if not event or event["status"] != "QUEUED":
                    return None
                ensure_unlocked(row["run_state"])
                body = WaitRequest.model_validate_json(wait["request"])
                grant = self._create_claim(repo, row, event, body.owner_instance)
                result = stop_wait(repo, wait, "event", grant=grant)
            repo.changed(sid)
            return result

    def commit(self, sid: str, body: AnalysisResult) -> CommittedAnalysis:
        request = canonical(body)
        with self.workflow.transaction(write=True) as repo:
            row = repo.session(sid)
            if body.session_id != sid or body.data_mode != row["data_mode"]:
                raise Problem(422, "INVALID_REQUEST", "Analysis belongs to another session or mode")
            previous = repo.db.execute("SELECT session_id,payload,receipt FROM analyses WHERE analysis_id=?",
                                       (body.analysis_id,)).fetchone()
            if previous:
                if previous["session_id"] == sid and previous["payload"] == request:
                    return CommittedAnalysis.model_validate_json(previous["receipt"])
                raise stale("IDEMPOTENCY_CONFLICT", row, "Analysis ID used for another payload")
            if repo.db.execute("SELECT 1 FROM analyses WHERE session_id=? AND event_id=?",
                               (sid, body.event_id)).fetchone():
                raise stale("ANALYSIS_ALREADY_COMMITTED", row, "Event already has a final analysis")
            ensure_unlocked(row["run_state"])
            claim, feedback = self._load_claim(repo, row, body)
            if claim["status"] != "PROCESSING":
                raise transition("Begin acknowledgment is required before committing")
            if body.based_on_plan_version != feedback.plan_version:
                raise stale("STALE_PLAN", row, "Analysis was based on another plan version")
            if body.based_on_project_revision != feedback.project_revision:
                raise stale("STALE_PROJECT", row, "Analysis was based on another project revision")
            check_analysis_transition(row["phase"], feedback, body)
            if body.finish_reason == "RESOLVED" or any(update.state == "confirmed" for update in body.candidate_updates):
                if feedback.event_type != EventType.VERIFY or body.outcome != "verified":
                    raise transition("Confirmation requires verified evidence")
                verification_tasks = {task.task_id for task in repo.plan(row).tasks if task.kind == "measurement"}
                if not any(
                    item.task_id in verification_tasks and item.status == "normal"
                    and any(isinstance(value, Measurement) and value.state == "measured" for value in item.values.values())
                    for item in feedback.results
                ):
                    raise transition("Confirmation requires a normal verification measurement")
            if body.finish_reason:
                reviews = repo.db.execute(
                    """SELECT review_id,payload FROM user_reviews WHERE session_id=? AND event_id=? AND kind='finish'
                       AND claim_id=? AND used=0 ORDER BY rowid DESC""", (sid, body.event_id, body.claim_id),
                ).fetchall()
                review = next((item for item in reviews if
                               UserReviewRequest.model_validate_json(item["payload"]).finish_reason == body.finish_reason), None)
                if review is None:
                    raise transition("A browser user must explicitly confirm the finish reason")
                repo.db.execute("UPDATE user_reviews SET used=1 WHERE review_id=?", (review["review_id"],))
            candidates = {item.candidate_id: item for item in repo.candidate_list(sid)}
            for update in body.candidate_updates:
                candidate = candidates.get(update.candidate_id)
                if candidate is None:
                    raise Problem(422, "INVALID_REQUEST", "Analysis references an unknown candidate")
                self.workflow._candidate_refs(repo, sid, body.based_on_project_revision, update.supports + update.contradicts)
                if update.state == "confirmed":
                    if (body.outcome != "verified" or feedback.event_type != EventType.VERIFY
                            or not feedback.results or any(item.status != "normal" for item in feedback.results)):
                        raise transition("Confirmation requires verified evidence, not an abnormal result alone")
                    if repo.evidence(body.event_id).evidence_snapshot_id not in update.supports:
                        raise Problem(422, "INVALID_REQUEST", "Decision is missing current verification evidence")
                if set(update.supports) & set(update.contradicts):
                    raise Problem(422, "INVALID_REQUEST", "The same evidence cannot support and contradict a candidate")
                candidate = candidate.model_copy(update={
                    "state": update.state, "priority": update.priority,
                    "evidence_ids": list(dict.fromkeys(update.supports + update.contradicts)),
                })
                repo.db.execute("UPDATE candidates SET payload=? WHERE session_id=? AND candidate_id=?",
                                (canonical(candidate), sid, update.candidate_id))
            if feedback.event_type == EventType.INTAKE:
                instruments = {
                    name for result in feedback.results if result.status in {"normal", "abnormal"}
                    for value in [result.values.get("instruments")] if isinstance(value, list)
                    for name in value if name in get_args(Instrument)
                }
                repo.db.execute("UPDATE sessions SET instruments=? WHERE session_id=?", (canonical(sorted(instruments)), sid))
            repo.db.execute("UPDATE feedback_events SET status='DONE' WHERE event_id=?", (body.event_id,))
            repo.db.execute("UPDATE claims SET status='COMMITTED' WHERE claim_id=?", (body.claim_id,))
            plan = None
            if body.next_plan is not None:
                plan = self.workflow.accept_plan(repo, repo.session(sid), body.next_plan, phase=body.proposed_phase)
            else:
                current = row["current_plan"] if row["phase"] == body.proposed_phase else None
                state = "AWAITING_USER" if current is not None else "PLANNING"
                if body.finish_reason:
                    state, current = "FINISHED", None
                elif body.outcome == "safety_blocked":
                    state, current = "SAFETY_STOPPED", None
                repo.db.execute("UPDATE sessions SET phase=?,run_state=?,current_plan=?,finish_reason=? WHERE session_id=?",
                                (body.proposed_phase, state, current, body.finish_reason, sid))
            repo.db.execute("UPDATE sessions SET advice=? WHERE session_id=?", (body.advice, sid))
            receipt = CommittedAnalysis(**VERSION, analysis_id=body.analysis_id, event_id=body.event_id,
                                        session_revision=row["revision"] + 1, committed_at=utc(repo.now),
                                        published_plan_version=plan.plan_version if plan else None)
            repo.db.execute("INSERT INTO analyses VALUES (?,?,?,?,?,?)",
                            (body.analysis_id, sid, body.event_id, body.claim_id, request, canonical(receipt)))
            view = repo.changed(sid)
            repo.history(sid, view.session_revision, "analysis", body)
            if plan:
                repo.history(sid, view.session_revision, "plan", plan)
            if body.finish_reason:
                report_for(repo, sid, view.session_revision)
            return receipt

    def report(self, sid: str, request: ReportRequest) -> ReportResult:
        scope, payload = f"report:{sid}", canonical(request)
        with self.workflow.transaction(write=True) as repo:
            repo.session(sid)
            previous = repo.replay(scope, "agent", request.request_id, payload, ReportResult)
            if previous:
                return previous
            result = report_for(repo, sid, request.session_revision)
            repo.remember(scope, "agent", request.request_id, payload, result)
            return result
