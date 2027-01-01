from collections.abc import Callable, Iterator
from contextlib import contextmanager
import hmac
import json
import re
from time import time

from pydantic import ValidationError

from ..adapters.easyeda.source import Design, EasyEda
from ..config import Settings
from ..domain.constraints import (
    VERSION, Problem, apply_plan_guards, canonical, digest, ensure_unlocked, new_id, not_found, safety,
    transition, utc,
)
from ..persistence.database import Database
from ..persistence.repository import ACTIVE_CLAIM, ACTIVE_EVENT, Repository, records, recovery
from ..schemas.api import (
    AttachmentRequest, CaptureRequest, CreatedSession, CreateSession, HistoryPage, ImportedProject, ImportProject,
    PendingFeedback, PublishPlan, PublishedPlan, SessionPage, PauseRequest, WaitResult,
)
from ..schemas.common import EventType
from ..schemas.eda import Artifact, CircuitSnapshot
from ..schemas.local import UserReview, UserReviewRequest
from ..schemas.planning import StagePlan
from ..schemas.workflow import Draft, EvidenceSnapshot, FeedbackEvent, Receipt, SessionView, validate_feedback_against_plan
from .projects import prepare, raw_from, save_snapshot


def workspace(sid: str) -> str:
    return f"/workspace/{sid}"


def stale(code, row, message):
    return Problem(409, code, message, revision=row["revision"])


def expect_revision(row, expected: int) -> None:
    if row["revision"] != expected:
        raise stale("STALE_SESSION", row, "Session changed; refresh before retrying")


def check_binding(row, current, data) -> None:
    if data.session_id != row["session_id"] or data.data_mode != row["data_mode"]:
        raise Problem(422, "INVALID_REQUEST", "Session or data mode differs from URL")
    if data.project_revision != row["project_revision"]:
        raise stale("STALE_PROJECT", row, "Project revision changed")
    if data.plan_version != current.plan_version or data.stage_id != current.stage_id:
        raise stale("STALE_PLAN", row, "Plan changed; refresh before retrying")


class Workflow:
    def __init__(self, database: Database, settings: Settings, clock: Callable[[], float] = time):
        self.database = database
        self.settings = settings
        self.clock = clock
        self.eda = EasyEda(settings.eda_executable, settings.eda_sources)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Repository]:
        with self.database.transaction(write=write) as connection:
            yield Repository(connection, self.clock())

    def cursor(self, scope: str, position: int) -> str:
        signature = hmac.digest(self.settings.agent_token.encode(), f"{scope}:{position}".encode(), "sha256").hex()
        return f"{position}_{signature}"

    def position(self, scope: str, cursor: str | None) -> int:
        if cursor is None:
            return 2**63 - 1
        value, _, proof = cursor.partition("_")
        if not re.fullmatch(r"[0-9]{1,19}", value) or len(proof) != 64:
            raise Problem(422, "INVALID_REQUEST", "Invalid pagination cursor")
        position = int(value)
        if position >= 2**63 or not hmac.compare_digest(self.cursor(scope, position), cursor):
            raise Problem(422, "INVALID_REQUEST", "Invalid pagination cursor")
        return position

    def next_cursor(self, scope: str, rows: list, limit: int) -> str | None:
        return self.cursor(scope, rows[limit - 1]["position"]) if len(rows) > limit else None

    def create(self, body: CreateSession) -> CreatedSession:
        request = canonical(body)
        with self.transaction(write=True) as repo:
            replay = repo.replay("create", "agent", body.request_id, request, CreatedSession)
            if replay is not None:
                return replay
            sid = new_id()
            repo.db.execute("INSERT INTO sessions(session_id,user_request,data_mode,created) VALUES (?,?,?,?)",
                            (sid, body.user_request, body.data_mode, repo.now))
            result = CreatedSession(**VERSION, session=repo.changed(sid, initial=True), workspace_url=workspace(sid))
            repo.remember("create", "agent", body.request_id, request, result)
            return result

    def sessions(self, limit: int, cursor: str | None) -> SessionPage:
        with self.transaction() as repo:
            rows = repo.db.execute(
                "SELECT *,rowid AS position FROM sessions WHERE rowid<? ORDER BY rowid DESC LIMIT ?",
                (self.position("sessions", cursor), limit + 1),
            ).fetchall()
            return SessionPage(**VERSION, items=[repo.view(row) for row in rows[:limit]],
                               next_cursor=self.next_cursor("sessions", rows, limit))

    def session(self, sid: str) -> SessionView:
        with self.transaction() as repo:
            return repo.view(repo.session(sid))

    def history(self, sid: str, limit: int, cursor: str | None) -> HistoryPage:
        scope = f"history:{sid}"
        with self.transaction() as repo:
            session = repo.session(sid)
            rows = repo.db.execute(
                """SELECT payload,sequence AS position FROM history_entries
                   WHERE session_id=? AND sequence<? ORDER BY sequence DESC LIMIT ?""",
                (sid, self.position(scope, cursor), limit + 1),
            ).fetchall()
            return HistoryPage(**VERSION, items=records(rows[:limit]), session_revision=session["revision"],
                               next_cursor=self.next_cursor(scope, rows, limit))

    @staticmethod
    def _candidate_refs(repo: Repository, sid: str, project_revision: str | None, identifiers: list[str]) -> None:
        for evidence_id in set(identifiers):
            item = repo.db.execute(
                "SELECT payload FROM evidence_snapshots WHERE session_id=? AND evidence_id=?", (sid, evidence_id),
            ).fetchone()
            if item is None or EvidenceSnapshot.model_validate_json(item["payload"]).submitted.project_revision != project_revision:
                raise Problem(422, "INVALID_REQUEST", "Evidence is not available for this project revision")

    def accept_plan(self, repo: Repository, row, plan: StagePlan, *, phase: str) -> StagePlan:
        sid = row["session_id"]
        if plan.session_id != sid or plan.data_mode != row["data_mode"]:
            raise Problem(422, "INVALID_REQUEST", "Plan belongs to another session or mode")
        if plan.project_revision != row["project_revision"]:
            raise stale("STALE_PROJECT", row, "Plan belongs to another project revision")
        if plan.plan_version != row["last_plan"] + 1:
            raise stale("STALE_PLAN", row, "Plan version must be the next session version")
        if plan.phase != phase:
            raise transition("Plan phase is not the authorized phase")
        for task in plan.tasks:
            shape = task.model_dump(mode="json")
            signature = canonical({key: shape[key] for key in (
                "kind", "instrument", "instrument_setting", "measurement_kind", "power_state",
                "test_point", "conditions", "expected", "input_fields",
            )})
            known = repo.db.execute("SELECT signature FROM task_identity WHERE session_id=? AND task_id=?",
                                    (sid, task.task_id)).fetchone()
            if known is not None and known["signature"] != signature:
                raise Problem(422, "INVALID_REQUEST", "Changed task needs a new task ID")
            if known is None:
                repo.db.execute("INSERT INTO task_identity VALUES (?,?,?)", (sid, task.task_id, signature))
            for ref in task.visual_refs:
                artifact = Artifact.model_validate_json(repo.artifact(sid, ref.artifact_id)["payload"])
                if not artifact.mime.startswith("image/") or artifact.project_revision != plan.project_revision:
                    raise Problem(422, "INVALID_REQUEST", "Visual reference is not a matching image artifact")
        current = {item.candidate_id: item for item in repo.candidate_list(sid)}
        for candidate in plan.candidates:
            self._candidate_refs(repo, sid, plan.project_revision, candidate.evidence_ids)
            previous = current.get(candidate.candidate_id)
            if previous:
                if (candidate.state, candidate.priority, candidate.evidence_ids) != (
                    previous.state, previous.priority, previous.evidence_ids,
                ):
                    raise transition("Candidate decisions must be made by a committed analysis")
            elif candidate.state == "confirmed":
                raise transition("Publishing a plan cannot confirm a new fault")
            repo.db.execute(
                """INSERT INTO candidates VALUES (?,?,?) ON CONFLICT(session_id,candidate_id)
                   DO UPDATE SET payload=excluded.payload""",
                (sid, candidate.candidate_id, canonical(candidate)),
            )
        plan = apply_plan_guards(plan, set(json.loads(row["instruments"])))
        repo.db.execute("INSERT INTO stage_plans VALUES (?,?,?,?,?)",
                        (sid, plan.plan_version, plan.stage_id, plan.project_revision, canonical(plan)))
        repo.db.execute(
            "UPDATE sessions SET phase=?,run_state='AWAITING_USER',current_plan=?,last_plan=? WHERE session_id=?",
            (phase, plan.plan_version, plan.plan_version, sid),
        )
        return plan

    def publish(self, sid: str, body: PublishPlan) -> PublishedPlan:
        request = canonical(body)
        scope = f"plans:{sid}"
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, PublishedPlan)
            if replay is not None:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            if repo.active_event(sid) is not None:
                raise transition("A pending event owns the current plan")
            plan = self.accept_plan(repo, row, body.plan, phase=row["phase"])
            view = repo.changed(sid)
            repo.history(sid, view.session_revision, "plan", plan)
            result = PublishedPlan(**VERSION, plan=plan, session_revision=view.session_revision, workspace_url=workspace(sid))
            repo.remember(scope, "agent", body.request_id, request, result)
            return result

    def current_plan(self, sid: str) -> StagePlan:
        with self.transaction() as repo:
            return repo.plan(repo.session(sid))

    @staticmethod
    def draft_view(repo: Repository, plan: StagePlan) -> Draft:
        row = repo.db.execute("SELECT payload FROM task_drafts WHERE session_id=? AND plan_version=?",
                              (plan.session_id, plan.plan_version)).fetchone()
        if row:
            return Draft.model_validate_json(row["payload"])
        return Draft(**VERSION, session_id=plan.session_id, stage_id=plan.stage_id, plan_version=plan.plan_version,
                     project_revision=plan.project_revision, data_mode=plan.data_mode, draft_revision=0, results=[])

    def draft(self, sid: str) -> Draft:
        with self.transaction() as repo:
            return self.draft_view(repo, repo.plan(repo.session(sid)))

    @staticmethod
    def _attachments(repo: Repository, sid: str, project_revision: str | None, results) -> None:
        for artifact_id in {artifact_id for task in results for artifact_id in task.attachment_ids}:
            artifact = Artifact.model_validate_json(repo.artifact(sid, artifact_id)["payload"])
            if artifact.project_revision != project_revision:
                raise Problem(422, "INVALID_REQUEST", "Attachment belongs to a different project revision")

    def save_draft(self, sid: str, data: Draft) -> Draft:
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            if row["current_plan"] is None:
                raise stale("STALE_PLAN", row, "No active plan")
            plan = repo.plan(row)
            check_binding(row, plan, data)
            current = self.draft_view(repo, plan)
            if current.draft_revision != data.draft_revision:
                raise stale("STALE_DRAFT", row, "Draft changed; fetch it before saving")
            task_fields = {task.task_id: {field.field_id for field in task.input_fields} for task in plan.tasks}
            if any(result.task_id not in task_fields or not set(result.values) <= task_fields[result.task_id]
                   for result in data.results):
                raise Problem(422, "INVALID_REQUEST", "Draft contains a task or field outside the plan")
            self._attachments(repo, sid, data.project_revision, data.results)
            result = data.model_copy(update={"draft_revision": data.draft_revision + 1})
            repo.db.execute(
                """INSERT INTO task_drafts VALUES (?,?,?,?) ON CONFLICT(session_id,plan_version)
                   DO UPDATE SET revision=excluded.revision,payload=excluded.payload""",
                (sid, data.plan_version, result.draft_revision, canonical(result)),
            )
            return result

    @staticmethod
    def invalidate_claim(repo: Repository, sid: str, *, requeue: bool) -> None:
        status = "RELEASED" if requeue else "CANCELLED"
        repo.db.execute(f"UPDATE claims SET status=? WHERE session_id=? AND status IN {ACTIVE_CLAIM}", (status, sid))
        event_status = "QUEUED" if requeue else "CANCELLED"
        repo.db.execute(f"UPDATE feedback_events SET status=? WHERE session_id=? AND status IN {ACTIVE_EVENT}",
                        (event_status, sid))

    def submit(self, sid: str, data: FeedbackEvent) -> tuple[Receipt, bool]:
        payload = canonical(data)
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            previous = repo.db.execute("SELECT payload,receipt FROM feedback_events WHERE session_id=? AND submission_id=?",
                                       (sid, data.submission_id)).fetchone()
            if previous:
                if previous["payload"] != payload:
                    raise stale("SUBMISSION_CONFLICT", row, "Submission ID was used for different feedback")
                return Receipt.model_validate_json(previous["receipt"]), True
            if (data.session_id, data.data_mode) != (sid, row["data_mode"]):
                raise Problem(422, "INVALID_REQUEST", "Feedback belongs to another session or mode")
            if data.event_type == EventType.SAFETY:
                if row["run_state"] == "FINISHED":
                    raise transition("Finished session cannot be reopened")
                self.invalidate_claim(repo, sid, requeue=False)
                active = repo.wait(sid)
                if active and active["status"] == "active":
                    stop_wait(repo, active, "cancelled", manual=False)
                # A risk report is durable immediately. The safety lock owns its recovery.
                event_status, run_state = "QUEUED", "SAFETY_STOPPED"
            else:
                ensure_unlocked(row["run_state"])
                if row["current_plan"] is None:
                    raise stale("STALE_PLAN", row, "No active plan")
                plan = repo.plan(row)
                check_binding(row, plan, data)
                current_draft = self.draft_view(repo, plan)
                if data.draft_revision != current_draft.draft_revision:
                    raise stale("STALE_DRAFT", row, "Feedback was based on an older draft")
                if repo.active_event(sid):
                    raise stale("FEEDBACK_IN_PROGRESS", row, "Another event already owns the session")
                try:
                    validate_feedback_against_plan(plan, data)
                except ValueError as exc:
                    raise Problem(422, "INVALID_REQUEST", str(exc)) from exc
                self._attachments(repo, sid, data.project_revision, data.results)
                event_status, run_state = "QUEUED", "FEEDBACK_QUEUED"
            event_id, evidence_id = new_id(), new_id()
            waiting = repo.wait(sid)
            automatic = waiting is not None and waiting["status"] == "active" and repo.now < waiting["deadline"]
            manual = ("no" if data.event_type == EventType.SAFETY else "unknown" if automatic else "yes")
            receipt = Receipt(
                **VERSION, session_id=sid, submission_id=data.submission_id, event_id=event_id,
                evidence_snapshot_id=evidence_id, event_status=event_status, analysis_status="NOT_STARTED",
                session_revision=row["revision"] + 1, saved_at=utc(repo.now), data_mode=data.data_mode,
                manual_resume_required=manual, resume_hint=recovery(sid, event_id) if manual != "no" else None,
            )
            evidence = EvidenceSnapshot(
                **VERSION, evidence_snapshot_id=evidence_id, event_id=event_id, submitted=data,
                frozen_at=utc(repo.now), content_digest=digest(payload.encode()),
            )
            repo.db.execute(
                """INSERT INTO feedback_events(event_id,session_id,submission_id,event_type,status,payload,receipt,created)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (event_id, sid, data.submission_id, data.event_type, event_status, payload, canonical(receipt), repo.now),
            )
            repo.db.execute("INSERT INTO evidence_snapshots VALUES (?,?,?,?)",
                            (evidence_id, sid, event_id, canonical(evidence)))
            if data.event_type == EventType.SAFETY:
                repo.db.execute("UPDATE sessions SET current_plan=NULL,advice=? WHERE session_id=?",
                                ("已记录安全停止。等待用户复核。", sid))
            repo.db.execute("UPDATE sessions SET run_state=? WHERE session_id=?", (run_state, sid))
            view = repo.changed(sid)
            repo.history(sid, view.session_revision, "event", repo.stored_event(repo.event(sid, event_id)))
            repo.history(sid, view.session_revision, "evidence", evidence)
            return receipt, False

    def pending(self, sid: str, limit: int, cursor: str | None, event_id: str | None) -> PendingFeedback:
        scope = f"pending:{sid}"
        with self.transaction() as repo:
            session = repo.view(repo.session(sid))
            if event_id:
                rows = [repo.event(sid, event_id)]
            else:
                rows = repo.db.execute(
                    f"""SELECT *,sequence AS position FROM feedback_events WHERE session_id=? AND status IN {ACTIVE_EVENT}
                        AND sequence<? ORDER BY sequence DESC LIMIT ?""",
                    (sid, self.position(scope, cursor), limit + 1),
                ).fetchall()
            return PendingFeedback(**VERSION, items=[repo.stored_event(row) for row in rows[:limit]],
                                   next_cursor=self.next_cursor(scope, rows, limit),
                                   manual_resume_required=session.manual_resume_required, resume_hint=session.resume_hint)

    def import_project(self, sid: str, body: ImportProject) -> ImportedProject:
        if body.source == "authorized_copy" or self.session(sid).data_mode == "real":
            return self._import_real(sid, body)
        return self._import_mock(sid, body)

    @staticmethod
    def _bind_snapshot(repo: Repository, row, snapshot: CircuitSnapshot) -> SessionView:
        sid = row["session_id"]
        if row["project_revision"] == snapshot.project_revision:
            return repo.view(row)
        Workflow.invalidate_claim(repo, sid, requeue=False)
        active = repo.wait(sid)
        if active and active["status"] == "active":
            stop_wait(repo, active, "cancelled")
        repo.db.execute("DELETE FROM candidates WHERE session_id=?", (sid,))
        repo.db.execute(
            """UPDATE sessions SET snapshot_id=?,project_revision=?,current_plan=NULL,advice=NULL,
               run_state='PLANNING' WHERE session_id=?""", (snapshot.snapshot_id, snapshot.project_revision, sid),
        )
        return repo.changed(sid)

    @staticmethod
    def _remember_binding(repo: Repository, sid: str, authorization: str | None, design: Design) -> None:
        if authorization:
            repo.db.execute("""INSERT INTO eda_bindings VALUES (?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET
                            authorization_id=excluded.authorization_id,live_board=excluded.live_board,
                            live_project=excluded.live_project""", (sid, authorization, design.board, design.project))
        else:
            repo.db.execute("DELETE FROM eda_bindings WHERE session_id=?", (sid,))

    def _import_real(self, sid: str, body: ImportProject) -> ImportedProject:
        request = canonical(body)
        scope = f"import:{sid}"
        design = None
        with self.transaction() as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, ImportedProject)
            if replay is not None:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            if row["data_mode"] != "real":
                raise Problem(501, "NOT_SUPPORTED", "The authorized EDA source requires a real session.")
            if body.source == "uploaded_export":
                artifact = repo.artifact(sid, body.artifact_id, content=True)
                meta = Artifact.model_validate_json(artifact["payload"])
                if meta.mime != "application/json" or meta.source != "user_upload" or meta.data_mode != "real":
                    raise Problem(422, "INVALID_REQUEST", "Upload a real JLCEDA JSON netlist export to this session.")
                design = Design("user_export", "Approved netlist export", netlist=artifact["content"])
        if design is None:
            design = self.eda.read(body.authorization_id, ["schematic", "netlist", "bom"])
        prepared = prepare(sid, body.confirmed_board_revision, design, self.clock())
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, ImportedProject)
            if replay is not None:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            snapshot = save_snapshot(repo, prepared)
            view = self._bind_snapshot(repo, row, snapshot)
            self._remember_binding(repo, sid, body.authorization_id, design)
            result = ImportedProject(**VERSION, project=view.project, session_revision=view.session_revision)
            repo.remember(scope, "agent", body.request_id, request, result)
            return result

    def capture_eda(self, sid: str, body: CaptureRequest) -> CircuitSnapshot:
        request = canonical(body)
        scope = f"capture:{sid}"
        with self.transaction() as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, CircuitSnapshot)
            if replay is not None:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            if row["data_mode"] != "real" or self.settings.eda_sources is None:
                raise Problem(501, "NOT_SUPPORTED", "The local EDA capture adapter requires an authorized real session.")
            binding = repo.db.execute("SELECT * FROM eda_bindings WHERE session_id=?", (sid,)).fetchone()
            if binding is None or binding["authorization_id"] != body.authorization_id or not row["snapshot_id"]:
                raise not_found()
            current = repo.circuit(sid, row["snapshot_id"])
            prior = Design(current.source, current.metadata.project_name, netlist=raw_from(repo, current, "netlist"),
                           bom=raw_from(repo, current, "bom"), board=binding["live_board"], project=binding["live_project"],
                           schematic=raw_from(repo, current, "schematic-artwork"))
        design = self.eda.read(body.authorization_id, body.capabilities, prior=prior)
        if (design.source, design.project, design.board) != (prior.source, prior.project, prior.board):
            raise Problem(422, "EDA_PARTIAL_DATA", "The bound EDA source or board changed. Confirm the board revision and import again.")
        prepared = prepare(sid, current.metadata.board_revision, design, self.clock())
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, CircuitSnapshot)
            if replay is not None:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            binding_now = repo.db.execute("SELECT * FROM eda_bindings WHERE session_id=?", (sid,)).fetchone()
            if binding_now is None or dict(binding_now) != dict(binding):
                raise not_found()
            snapshot = save_snapshot(repo, prepared)
            self._bind_snapshot(repo, row, snapshot)
            self._remember_binding(repo, sid, body.authorization_id, design)
            repo.remember(scope, "agent", body.request_id, request, snapshot)
            return snapshot

    def _import_mock(self, sid: str, body: ImportProject) -> ImportedProject:
        scope, request = f"import:{sid}", canonical(body)
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            replay = repo.replay(scope, "agent", body.request_id, request, ImportedProject)
            if replay:
                return replay
            ensure_unlocked(row["run_state"])
            expect_revision(row, body.expected_session_revision)
            if row["data_mode"] != "mock" or body.source != "uploaded_export":
                raise Problem(501, "NOT_SUPPORTED", "Only explicitly uploaded mock circuit snapshots are available")
            artifact = repo.artifact(sid, body.artifact_id, content=True)
            meta = Artifact.model_validate_json(artifact["payload"])
            if meta.mime != "application/json" or meta.source != "user_upload":
                raise Problem(422, "INVALID_REQUEST", "Mock import requires an uploaded JSON snapshot")
            try:
                original = CircuitSnapshot.model_validate_json(artifact["content"])
            except ValidationError as exc:
                raise Problem(422, "INVALID_REQUEST", "Uploaded mock snapshot failed contract checks") from exc
            if original.data_mode != "mock":
                raise Problem(422, "INVALID_REQUEST", "A real snapshot cannot be imported as mock")
            revision = digest(canonical({"content": meta.sha256, "board_revision": body.confirmed_board_revision}).encode())
            known = repo.db.execute("SELECT snapshot_id FROM project_snapshots WHERE session_id=? AND project_revision=?",
                                    (sid, revision)).fetchone()
            snapshot_id = known["snapshot_id"] if known else new_id()
            if not known:
                data = original.model_dump(mode="json")
                data.update(session_id=sid, snapshot_id=snapshot_id, project_revision=revision, visual_refs=[])
                data["metadata"].update(captured_at=utc(repo.now), board_revision=body.confirmed_board_revision)
                for item in data["provenance"] + data["pcb_locations"]:
                    item["artifact_id"] = None
                snapshot = CircuitSnapshot.model_validate(data)
                repo.db.execute("INSERT INTO project_snapshots VALUES (?,?,?,?)",
                                (snapshot_id, sid, revision, canonical(snapshot)))
            snapshot = repo.circuit(sid, snapshot_id) if known else snapshot
            view = self._bind_snapshot(repo, row, snapshot)
            result = ImportedProject(**VERSION, project=view.project, session_revision=view.session_revision)
            repo.remember(scope, "agent", body.request_id, request, result)
            return result

    def circuit(self, sid: str, snapshot_id: str | None) -> CircuitSnapshot:
        with self.transaction() as repo:
            session = repo.session(sid)
            if snapshot_id is None and session["snapshot_id"] is None:
                raise Problem(501, "NOT_SUPPORTED", "No authorized circuit has been imported into this session.")
            return repo.circuit(sid, snapshot_id or session["snapshot_id"])

    def current_circuit(self, sid: str, snapshot_id: str, revision: str) -> CircuitSnapshot:
        with self.transaction() as repo:
            row = repo.session(sid)
            snapshot = repo.circuit(sid, snapshot_id)
            if snapshot.project_revision != revision or row["project_revision"] != revision:
                raise stale("STALE_PROJECT", row, "Graph query does not match the current project revision.")
            return snapshot

    def attach(self, sid: str, subject: str, body: AttachmentRequest, media: str, content: bytes) -> tuple[Artifact, bool]:
        scope, file_digest = f"attachments:{sid}", digest(content)
        request = canonical({"meta": body.model_dump(mode="json"), "mime": media, "digest": file_digest})
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            previous = repo.replay(scope, subject, body.request_id, request, Artifact)
            if previous:
                return previous, True
            if row["project_revision"] != body.project_revision:
                raise stale("STALE_PROJECT", row, "Attachment was uploaded for an older project revision")
            artifact = Artifact(
                **VERSION, artifact_id=new_id(), session_id=sid, mime=media, size_bytes=len(content), sha256=file_digest,
                project_revision=body.project_revision, data_mode=row["data_mode"], source="user_upload",
                created_at=utc(repo.now),
            )
            repo.save_artifact(artifact, content)
            view = repo.changed(sid)
            repo.history(sid, view.session_revision, "artifact", artifact)
            repo.remember(scope, subject, body.request_id, request, artifact)
            return artifact, False

    def artifact(self, sid: str, artifact_id: str, content: bool) -> tuple[Artifact, bytes | None]:
        with self.transaction() as repo:
            row = repo.artifact(sid, artifact_id, content=content)
            return Artifact.model_validate_json(row["payload"]), row["content"] if content else None

    def review(self, sid: str, subject: str, body: UserReviewRequest) -> UserReview:
        scope, request = f"review:{sid}", canonical(body)
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            previous = repo.replay(scope, subject, body.request_id, request, UserReview)
            if previous:
                return previous
            expect_revision(row, body.expected_session_revision)
            claim_id = None
            if body.kind == "safety":
                if row["run_state"] != "SAFETY_STOPPED" or body.finish_reason is not None:
                    raise transition("Safety review requires a safety-stopped session")
                event = repo.db.execute("SELECT event_id FROM feedback_events WHERE session_id=? ORDER BY sequence DESC",
                                        (sid,)).fetchone()
            else:
                if row["run_state"] != "ANALYZING" or body.finish_reason is None:
                    raise transition("Finish review requires an active analysis and outcome")
                event = repo.active_event(sid)
                claim = repo.active_claim(sid)
                if claim is None or claim["expires"] <= repo.now:
                    raise transition("Finish review requires a valid claim")
                claim_id = claim["claim_id"]
            if event is None:
                raise transition("No event is available to review")
            review = UserReview(**VERSION, review_id=new_id(), session_id=sid, event_id=event["event_id"],
                                kind=body.kind, confirmed_at=utc(repo.now))
            repo.db.execute(
                """INSERT INTO user_reviews(review_id,session_id,event_id,kind,payload,browser_subject,claim_id)
                   VALUES (?,?,?,?,?,?,?)""",
                (review.review_id, sid, review.event_id, body.kind, canonical(body), subject, claim_id),
            )
            repo.remember(scope, subject, body.request_id, request, review)
            return review

    def pause(self, sid: str, subject: str, body: PauseRequest) -> SessionView:
        scope, request = f"pause:{sid}", canonical(body)
        with self.transaction(write=True) as repo:
            row = repo.session(sid)
            previous = repo.replay(scope, subject, body.request_id, request, SessionView)
            if previous:
                return previous
            expect_revision(row, body.expected_session_revision)
            if row["run_state"] == "FINISHED":
                raise transition("Finished session cannot be paused or resumed")
            if body.action == "pause":
                ensure_unlocked(row["run_state"])
                self.invalidate_claim(repo, sid, requeue=True)
                active = repo.wait(sid)
                if active and active["status"] == "active":
                    stop_wait(repo, active, "cancelled")
                state = "PAUSED"
            elif row["run_state"] == "SAFETY_STOPPED":
                review = repo.db.execute(
                    """SELECT review_id FROM user_reviews WHERE session_id=? AND review_id=? AND kind='safety'
                       AND used=0 AND event_id=(SELECT event_id FROM feedback_events WHERE session_id=?
                       ORDER BY sequence DESC LIMIT 1)""", (sid, body.safety_review_id, sid),
                ).fetchone()
                if review is None:
                    raise safety()
                repo.db.execute("UPDATE user_reviews SET used=1 WHERE review_id=?", (review["review_id"],))
                self.invalidate_claim(repo, sid, requeue=False)
                state = "PLANNING"
            elif row["run_state"] == "PAUSED":
                if repo.active_event(sid):
                    state = "FEEDBACK_QUEUED"
                else:
                    state = "AWAITING_USER" if row["current_plan"] is not None else "PLANNING"
            else:
                raise transition("Session is not paused")
            repo.db.execute("UPDATE sessions SET run_state=? WHERE session_id=?", (state, sid))
            view = repo.changed(sid)
            repo.remember(scope, subject, body.request_id, request, view)
            return view


def stop_wait(repo: Repository, wait, outcome: str, *, grant=None, manual: bool = True) -> WaitResult:
    sid = wait["session_id"]
    queued = repo.active_event(sid)
    result = WaitResult(
        **VERSION, outcome=outcome, wait=repo.wait_view(wait, status=outcome), grant=grant,
        manual_resume_required="yes" if manual and not grant else "unknown" if grant else "no",
        resume_hint=recovery(sid, queued["event_id"] if queued else None) if manual else None,
    )
    repo.db.execute("UPDATE waits SET status=?,result=? WHERE wait_id=?", (outcome, canonical(result), wait["wait_id"]))
    return result
