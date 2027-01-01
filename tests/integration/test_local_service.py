from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from boardtrace.api.app import create_app
from boardtrace.config import Settings
from boardtrace.persistence.repository import Repository
from boardtrace.schemas.api import Error
from boardtrace.schemas.workflow import SessionView


FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "valid"
VERSION = {"schema_version": "1.0"}
HEADERS = {"X-BoardTrace-Schema-Version": "1.0"}
TOKEN = "test-agent-" + uuid4().hex


def uid():
    return str(uuid4())


def fixture(name):
    return json.loads((FIXTURES / (name + ".json")).read_text(encoding="utf-8"))


class Scenario:
    """Use the same wire flow with an in-process client or the loopback server."""

    def __init__(self, client, origin):
        self.client = client
        self.origin = origin
        self.agent = {**HEADERS, "Authorization": "Bearer " + TOKEN}
        self.browser = {**HEADERS, "Origin": origin}

    def call(self, method, path, status, *, user=False, **kwargs):
        response = self.client.request(
            method, "/api/v1" + path, headers=self.browser if user else self.agent, **kwargs,
        )
        assert response.status_code == status, (method, path, response.status_code, response.text)
        return response

    def okay(self, method, path, status=200, *, user=False, **kwargs):
        return self.call(method, path, status, user=user, **kwargs).json()

    def error(self, method, path, status, code, **kwargs):
        response = self.call(method, path, status, **kwargs)
        error = Error.model_validate_json(response.content)
        assert error.code == code, error
        return error

    def mutation(self, **fields):
        return dict(VERSION, request_id=uid(), expected_session_revision=self.view()["session_revision"], **fields)

    def create(self, mode="mock"):
        created = self.okay("POST", "/sessions", 201, json=dict(
            VERSION, request_id=uid(), data_mode=mode, user_request="Synthetic test session",
        ))
        self.sid = created["session"]["session_id"]
        self.path = "/sessions/" + self.sid
        self.authorize()
        return created

    def authorize(self):
        ticket = self.okay("POST", self.path + "/browser-access", 201)
        exchange = dict(VERSION, ticket=ticket["ticket"])
        context = self.okay("POST", "/browser/exchange", user=True, json=exchange)
        self.browser["X-BoardTrace-CSRF"] = context["csrf_token"]
        return exchange

    def view(self) -> dict:
        return self.okay("GET", self.path)

    def plan(self, version=1, phase="INTAKE"):
        plan = fixture("plan-intake")
        plan.update(session_id=self.sid, plan_version=version, phase=phase)
        return plan

    def publish(self, plan):
        return self.okay("POST", self.path + "/plans", 201, json=self.mutation(plan=plan))

    def feedback(self, kind="intake", **values):
        draft = self.okay("GET", self.path + "/drafts", user=True)
        body = fixture("feedback-workflow")["events"][kind]
        body.update({key: value for key, value in draft.items() if key != "results"})
        body.update(submission_id=uid(), **values)
        return body

    def submit(self, body):
        return self.okay("POST", self.path + "/events", 201, user=True, json=body)

    def claim_body(self, event_id):
        return dict(VERSION, request_id=uid(), event_id=event_id, owner_instance=uid())

    def claim(self, event_id):
        return self.okay("POST", self.path + "/claims", 201, json=self.claim_body(event_id))

    @staticmethod
    def claim_action(claim):
        return dict(VERSION, request_id=uid(), event_id=claim["event_id"], claim_id=claim["claim_id"],
                    owner_instance=claim["owner_instance"], expected_lease_revision=claim["lease_revision"])

    def begin(self, claim):
        return self.okay("POST", self.path + "/analysis/begin", json=self.claim_action(claim))

    def analysis(self, grant, **fields):
        claim, feedback = grant["claim"], grant["evidence"]["submitted"]
        body = dict(VERSION, session_id=self.sid, analysis_id=uid(), event_id=claim["event_id"],
                    claim_id=claim["claim_id"], owner_instance=claim["owner_instance"], data_mode=feedback["data_mode"],
                    based_on_plan_version=feedback["plan_version"], based_on_project_revision=feedback["project_revision"],
                    outcome="continue", candidate_updates=[], advice="Synthetic analysis", proposed_phase="INTAKE",
                    next_plan=None, report_updates=[], safety_flags=[])
        body.update(fields)
        return body

    def upload(self, data, mime="application/json", filename="../../external.json", status=201):
        return self.call("POST", self.path + "/attachments", status, user=True,
                         files={"file": (filename, data, mime)},
                         data={"meta": json.dumps(dict(VERSION, request_id=uid(), project_revision=None))})


class ServiceTests(unittest.TestCase):
    def setUp(self):
        local = self.enterContext(TemporaryDirectory())
        self.now = time()
        self.settings = Settings(Path(local) / "state.sqlite3", TOKEN, upload_limit=4096)
        self.client = self.enterContext(self.connect())
        self.flow = Scenario(self.client, self.settings.origin)
        self.flow.create()
        self.path = self.flow.path

    def connect(self):
        return TestClient(create_app(self.settings, clock=lambda: self.now), base_url=self.settings.origin)

    def test_workflow_versions_idempotency_and_consultation(self):
        f = self.flow
        plan = f.plan()
        f.publish(plan)
        old_draft = f.okay("GET", self.path + "/drafts", user=True)
        event = f.feedback()
        draft = dict(old_draft, results=event["results"])
        saved = f.okay("PATCH", self.path + "/drafts", user=True, json=draft)
        f.error("PATCH", self.path + "/drafts", 409, "STALE_DRAFT", user=True, json=draft)
        f.error("POST", self.path + "/events", 409, "STALE_DRAFT", user=True, json=event)
        event["draft_revision"] = saved["draft_revision"]
        receipt = f.submit(event)
        self.assertEqual(receipt, f.okay("POST", self.path + "/events", user=True, json=event))
        f.error("POST", self.path + "/events", 409, "SUBMISSION_CONFLICT", user=True, json=dict(event, notes="changed"))
        f.error("POST", self.path + "/events", 409, "FEEDBACK_IN_PROGRESS", user=True, json=f.feedback())

        with ThreadPoolExecutor(max_workers=2) as pool:
            def claim():
                return self.client.post("/api/v1" + self.path + "/claims", headers=f.agent,
                                        json=f.claim_body(receipt["event_id"]))
            attempts = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual([201, 409], sorted(response.status_code for response in attempts))
        denied = next(response for response in attempts if response.status_code == 409)
        self.assertEqual(denied.json()["code"], "EVENT_ALREADY_CLAIMED")
        grant = next(response.json() for response in attempts if response.status_code == 201)
        self.assertEqual(grant["evidence"]["submitted"]["draft_revision"], saved["draft_revision"])
        self.assertIsNone(SessionView.model_validate(f.view()).begin_ack_at)
        analysis = f.analysis(grant, proposed_phase="DESIGN_REVIEW", next_plan=f.plan(2, "DESIGN_REVIEW"))
        commit = self.path + "/analysis/commit"
        f.error("POST", commit, 409, "INVALID_TRANSITION", json=analysis)
        action = f.claim_action(grant["claim"])
        begun = f.okay("POST", self.path + "/analysis/begin", json=action)
        self.assertEqual(begun, f.okay("POST", self.path + "/analysis/begin", json=action))
        self.assertEqual(f.view()["run_state"], "ANALYZING")
        result = f.okay("POST", commit, json=analysis)
        self.assertEqual(result, f.okay("POST", commit, json=analysis))
        f.error("POST", commit, 409, "IDEMPOTENCY_CONFLICT", json=dict(analysis, advice="changed"))
        f.error("POST", commit, 409, "ANALYSIS_ALREADY_COMMITTED", json=dict(analysis, analysis_id=uid()))
        f.error("POST", self.path + "/events", 409, "STALE_PLAN", user=True, json=dict(event, submission_id=uid()))
        self.assertEqual(f.okay("GET", self.path + "/plans/current")["plan_version"], 2)
        consultation = f.feedback("consultation")
        consultation["results"] = []
        queued = f.submit(consultation)
        grant = f.claim(queued["event_id"])
        f.begin(grant["claim"])
        analysis = f.analysis(grant, outcome="advice_only", proposed_phase="PHYSICAL_TEST")
        f.error("POST", commit, 409, "INVALID_TRANSITION", json=analysis)
        f.okay("POST", commit, json=dict(analysis, proposed_phase="DESIGN_REVIEW"))
        self.assertEqual(f.view()["phase"], "DESIGN_REVIEW")
        self.assertEqual(f.okay("GET", self.path + "/drafts", user=True)["draft_revision"], 0)
        history = f.okay("GET", self.path + "/history", params={"limit": 2})
        self.assertEqual(len(history["items"]), 2)
        self.assertTrue(f.okay("GET", self.path + "/history", params={"cursor": history["next_cursor"]})["items"])
        f.error("GET", "/sessions", 422, "INVALID_REQUEST", params={"cursor": history["next_cursor"]})

    def test_atomic_commit_rolls_back_every_change(self):
        f = self.flow
        f.publish(f.plan())
        receipt = f.submit(f.feedback())
        grant = f.claim(receipt["event_id"])
        f.begin(grant["claim"])
        analysis = f.analysis(grant, proposed_phase="DESIGN_REVIEW", next_plan=f.plan(2, "DESIGN_REVIEW"))
        revision = f.view()["session_revision"]
        with patch.object(Repository, "history", side_effect=sqlite3.OperationalError("private details")):
            err = f.error("POST", self.path + "/analysis/commit", 500, "INTERNAL_ERROR", json=analysis)
        self.assertNotIn("private", err.message)
        self.assertEqual(f.view()["session_revision"], revision)
        self.assertEqual(f.view()["run_state"], "ANALYZING")
        self.assertEqual(f.okay("GET", self.path + "/plans/current")["plan_version"], 1)
        with closing(sqlite3.connect(self.settings.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM analyses").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT max(revision) FROM notifications").fetchone()[0], revision)
        self.assertEqual(f.okay("POST", self.path + "/analysis/commit", json=analysis)["published_plan_version"], 2)

    def test_renew_expire_restart_and_release(self):
        f = self.flow
        f.publish(f.plan())
        feedback = f.feedback()
        receipt = f.submit(feedback)
        grant = f.claim(receipt["event_id"])
        begun = f.begin(grant["claim"])
        self.now += 8
        action = f.claim_action(begun)
        renewed = f.okay("POST", self.path + "/analysis/renew", json=action)
        self.assertGreater(renewed["lease_revision"], begun["lease_revision"])
        self.assertEqual(renewed["begin_ack_at"], begun["begin_ack_at"])
        self.assertEqual(renewed, f.okay("POST", self.path + "/analysis/renew", json=action))
        f.error("POST", self.path + "/analysis/renew", 409, "INVALID_TRANSITION", json=dict(action, request_id=uid()))
        f.error("POST", self.path + "/analysis/release", 404, "NOT_FOUND",
                json=dict(f.claim_action(renewed), owner_instance=uid(), reason="failed"))
        self.now += 121
        f.error("POST", self.path + "/analysis/commit", 409, "CLAIM_EXPIRED", json=f.analysis(grant))
        second = f.claim(receipt["event_id"])
        self.assertNotEqual(second["claim"]["claim_id"], grant["claim"]["claim_id"])
        self.client.__exit__(None, None, None)
        with self.connect() as restarted:
            restarted.cookies.update(self.client.cookies)
            f.client = restarted
            self.assertEqual(f.view()["run_state"], "FEEDBACK_QUEUED")
            f.error("POST", self.path + "/analysis/begin", 409, "CLAIM_EXPIRED", json=f.claim_action(second["claim"]))
            third = f.claim(receipt["event_id"])
            self.assertEqual(second["evidence"], third["evidence"])
            release = dict(f.claim_action(third["claim"]), reason="user_requested")
            answer = f.okay("POST", self.path + "/analysis/release", json=release)
            self.assertEqual(answer, f.okay("POST", self.path + "/analysis/release", json=release))
            self.assertEqual(f.okay("GET", self.path + "/pending")["items"][0]["event_status"], "QUEUED")

    def test_browser_access_upload_and_mock_import(self):
        f = self.flow
        exchange = f.authorize()
        f.error("POST", "/browser/exchange", 401, "UNAUTHENTICATED", user=True, json=exchange)
        self.assertEqual(self.client.get("/api/v1" + self.path).status_code, 409)
        self.assertEqual(self.client.get("/api/v1" + self.path, headers=dict(HEADERS, Host="evil.invalid")).status_code, 403)
        self.assertEqual(self.client.get("/api/v1/sessions", headers=HEADERS).status_code, 401)
        f.publish(f.plan())
        event = f.feedback()
        for extra in ({}, {"Origin": f.origin}, {"Origin": "http://evil.invalid", "X-BoardTrace-CSRF": f.browser["X-BoardTrace-CSRF"]}):
            response = self.client.post("/api/v1" + self.path + "/events", headers={**HEADERS, **extra}, json=event)
            self.assertEqual(Error.model_validate_json(response.content).code, "FORBIDDEN")
        self.assertEqual(f.upload(b"<svg/>", mime="image/svg+xml", status=415).json()["code"], "UNSUPPORTED_MEDIA_TYPE")
        self.assertEqual(f.upload(b"0" * 4097, mime="text/plain", status=413).json()["code"], "PAYLOAD_TOO_LARGE")
        self.assertEqual(f.upload(b"0" * 25000, mime="text/plain", status=413).json()["code"], "PAYLOAD_TOO_LARGE")
        data = json.dumps(fixture("design-knowledge")["circuit"], ensure_ascii=False, separators=(",", ":")).encode()
        upload = f.upload(data).json()
        artifact = self.path + "/artifacts/" + upload["artifact_id"]
        self.assertEqual(f.call("GET", artifact + "?content=1", 200, user=True).content, data)
        f.error("GET", artifact, 422, "INVALID_REQUEST", params={"path": "../files"})
        f.error("GET", self.path + "/artifacts/%2E%2E%5Cexternal", 422, "INVALID_REQUEST")
        other = f.okay("POST", "/sessions", 201, json=dict(VERSION, request_id=uid(), data_mode="mock", user_request="Other"))
        other_path = "/sessions/" + other["session"]["session_id"]
        self.assertEqual(self.client.get("/api/v1" + other_path, headers={**HEADERS, "Cookie":
                         "boardtrace_session=" + self.client.cookies.get("boardtrace_session")}).status_code, 404)
        f.error("GET", other_path + "/artifacts/" + upload["artifact_id"], 404, "NOT_FOUND")
        body = f.mutation(source="uploaded_export", authorization_id=None, artifact_id=upload["artifact_id"],
                          confirmed_board_revision="synthetic-rev")
        imported = f.okay("POST", self.path + "/project/import", json=body)
        self.assertEqual(imported, f.okay("POST", self.path + "/project/import", json=body))
        self.assertEqual(f.okay("GET", self.path + "/circuit")["data_mode"], "mock")
        f.error("GET", self.path + "/plans/current", 404, "NOT_FOUND")
        f.error("POST", self.path + "/events", 409, "STALE_PLAN", user=True, json=event)
        f.error("POST", self.path + "/eda/capture", 501, "NOT_SUPPORTED",
                json=f.mutation(authorization_id=uid(), capabilities=["schematic"]))

    def test_safety_stop_preempts_and_requires_user_review(self):
        f = self.flow
        f.publish(f.plan())
        grant = f.claim(f.submit(f.feedback())["event_id"])
        f.begin(grant["claim"])
        safety = fixture("feedback-workflow")["events"]["safety_stop"]
        safety.update(session_id=f.sid, submission_id=uid())
        receipt = f.submit(safety)
        self.assertEqual(f.view()["run_state"], "SAFETY_STOPPED")
        f.error("POST", self.path + "/analysis/commit", 412, "SAFETY_BLOCKED", json=f.analysis(grant))
        f.error("POST", self.path + "/plans", 412, "SAFETY_BLOCKED", json=f.mutation(plan=f.plan(2)))
        pause = f.mutation(action="resume", reason="Synthetic review")
        f.error("POST", self.path + "/pause", 412, "SAFETY_BLOCKED", json=pause)
        review = f.mutation(kind="safety", confirmed=True, reason="Synthetic review")
        f.error("POST", self.path + "/reviews", 403, "FORBIDDEN", json=review)
        approved = f.okay("POST", self.path + "/reviews", 201, user=True, json=review)
        self.assertEqual(approved["event_id"], receipt["event_id"])
        resumed = f.okay("POST", self.path + "/pause", json=dict(pause, safety_review_id=approved["review_id"]))
        self.assertEqual(resumed["run_state"], "PLANNING")
        self.assertIsNone(resumed["plan_version"])
        f.publish(f.plan(2))

    def test_pause_and_resume_preserve_draft_and_queued_evidence(self):
        f = self.flow
        f.publish(f.plan())
        body = f.feedback()
        draft = f.okay("GET", self.path + "/drafts", user=True)
        saved = f.okay("PATCH", self.path + "/drafts", user=True, json=dict(draft, results=body["results"]))
        body["draft_revision"] = saved["draft_revision"]
        grant = f.claim(f.submit(body)["event_id"])
        f.begin(grant["claim"])
        payload = f.mutation(action="pause", reason="Synthetic operator pause")
        paused = f.okay("POST", self.path + "/pause", user=True, json=payload)
        self.assertEqual(paused["run_state"], "PAUSED")
        self.assertEqual(f.okay("GET", self.path + "/drafts", user=True), saved)
        f.error("POST", self.path + "/claims", 409, "INVALID_TRANSITION", json=f.claim_body(grant["claim"]["event_id"]))
        resumed = f.okay("POST", self.path + "/pause", user=True, json=f.mutation(action="resume", reason="Continue"))
        self.assertEqual(resumed["run_state"], "FEEDBACK_QUEUED")
        f.error("POST", self.path + "/analysis/commit", 409, "CLAIM_EXPIRED", json=f.analysis(grant))
        restored = f.claim(grant["claim"]["event_id"])
        self.assertEqual(restored["evidence"], grant["evidence"])

    def test_unresolved_finish_has_revision_bound_escaped_report(self):
        f = self.flow
        plan = f.plan()
        candidates = fixture("plan-power")["candidates"]
        candidate = deepcopy(candidates[0])
        candidate.update(label="<script>alert(1)</script> [link](https://example.com)", state="suspected", evidence_ids=[])
        plan["candidates"] = [candidate]
        f.publish(plan)
        before = f.view()["session_revision"]
        earlier = f.okay("POST", self.path + "/reports", 201, json=dict(VERSION, request_id=uid(), session_revision=before))
        body = f.feedback()
        body["results"][0]["status"] = "abnormal"
        body["notes"] = "<img src=x onerror=alert(1)>"
        grant = f.claim(f.submit(body)["event_id"])
        f.begin(grant["claim"])
        update = dict(candidate_id=candidate["candidate_id"], state="confirmed", priority=candidate["priority"],
                      supports=[grant["evidence"]["evidence_snapshot_id"]], contradicts=[], reason="single abnormal result")
        f.error("POST", self.path + "/analysis/commit", 409, "INVALID_TRANSITION",
                json=f.analysis(grant, candidate_updates=[update]))
        attempt = f.analysis(grant, outcome="unresolved", proposed_phase="DONE", finish_reason="UNRESOLVED")
        f.error("POST", self.path + "/analysis/commit", 409, "INVALID_TRANSITION", json=attempt)
        f.okay("POST", self.path + "/reviews", 201, user=True,
               json=f.mutation(kind="finish", confirmed=True, finish_reason="UNRESOLVED", reason="Synthetic user finish"))
        result = f.okay("POST", self.path + "/analysis/commit", json=attempt)
        self.assertEqual(f.view()["run_state"], "FINISHED")
        latest = self.path + "/reports/latest"
        saved = f.okay("GET", latest, user=True)
        self.assertEqual(saved["session_revision"], result["session_revision"])
        self.assertEqual(f.okay("GET", latest, user=True, params={"session_revision": before}), earlier)
        request = dict(VERSION, request_id=uid(), session_revision=result["session_revision"])
        report = f.okay("POST", self.path + "/reports", 201, json=request)
        self.assertEqual(report, saved)
        self.assertEqual(report, f.okay("POST", self.path + "/reports", 201, json=request))
        markdown = f.call("GET", self.path + "/artifacts/" + report["markdown_artifact_id"] + "?content=1", 200).text
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("<img", markdown)
        self.assertNotIn("[link](", markdown)
        self.assertIn("&lt;script&gt;", markdown)
        record = f.okay("GET", self.path + "/artifacts/" + report["json_artifact_id"] + "?content=1")
        self.assertEqual(record["confirmed_faults"], [])
        self.assertEqual(record["unresolved_candidates"], [candidate["label"]])
        self.assertEqual(record["data_mode"], "mock")
        self.assertEqual(record["finish_review_reason"], "Synthetic user finish")
        self.assertEqual(record["reported_revision"], result["session_revision"])
        evidence = next(item["payload"] for item in record["records"] if item["kind"] == "evidence")
        self.assertEqual(evidence, grant["evidence"])
        self.assertEqual(record["knowledge_references"]["unresolved_rule_ids"], candidate["rule_ids"])
        share = self.path + "/reports/" + report["report_id"] + "/share"
        summary = f.okay("GET", share, user=True, params={"format": "json"})
        self.assertEqual(summary["finish_reason"], "UNRESOLVED")
        self.assertEqual(summary["results"]["abnormal"], 1)
        self.assertEqual(summary["plans"], 1)
        self.assertEqual(summary["candidates"]["suspected"], 1)
        earlier_summary = f.okay("GET", self.path + "/reports/" + earlier["report_id"] + "/share", params={"format": "json"})
        self.assertIsNone(earlier_summary["finish_reason"])
        self.assertEqual(earlier_summary["results"]["abnormal"], 0)
        for format in ("markdown", "json"):
            output = f.call("GET", share, 200, user=True, params={"format": format}).text
            for value in (f.sid, report["report_id"], candidate["label"], body["notes"], "Synthetic user finish", "multimeter"):
                self.assertNotIn(value, output)
        other_client = TestClient(self.client.app, base_url=self.settings.origin)
        self.addCleanup(other_client.close)
        other = Scenario(other_client, self.settings.origin)
        other.create()
        other.call("GET", share, 401, user=True)
        other.call("GET", latest, 401, user=True)
        other.call("GET", other.path + "/reports/" + report["report_id"] + "/share", 404, user=True)
        self.assertEqual(f.call("GET", self.path + "/artifacts/" + report["markdown_artifact_id"] + "?content=1", 200).text,
                         markdown)

    def test_reserved_capabilities_are_disabled_and_session_scoped(self):
        f = self.flow
        self.assertEqual(f.okay("GET", "/capabilities"), dict(VERSION, serial_capture=False, firmware_project=False))
        f.call("GET", "/capabilities", 401, user=True)
        f.error("GET", f.path + "/reports/latest", 404, "NOT_FOUND")
        for suffix in ("/serial-capture", "/firmware-project"):
            f.error("GET", f.path + suffix, 501, "NOT_SUPPORTED")
            self.assertEqual(f.call("GET", f.path + suffix, 501, user=True).json()["code"], "NOT_SUPPORTED")
            f.call("GET", "/sessions/" + uid() + suffix, 401, user=True)

    def test_concurrent_sessions_keep_feedback_and_reports_separate(self):
        other_client = TestClient(self.client.app, base_url=self.settings.origin)
        self.addCleanup(other_client.close)
        other = Scenario(other_client, self.settings.origin)
        other.create()
        shared_submission, shared_report_request = uid(), uid()

        def diagnose(flow, note):
            flow.publish(flow.plan())
            body = flow.feedback(notes=note)
            body["submission_id"] = shared_submission
            receipt = flow.submit(body)
            grant = flow.claim(receipt["event_id"])
            flow.begin(grant["claim"])
            commit = flow.okay("POST", flow.path + "/analysis/commit", json=flow.analysis(grant))
            report = flow.okay("POST", flow.path + "/reports", 201, json=dict(
                VERSION, request_id=shared_report_request, session_revision=commit["session_revision"],
            ))
            content = flow.okay("GET", flow.path + "/artifacts/" + report["json_artifact_id"] + "?content=1", user=True)
            evidence = [item["payload"]["submitted"] for item in content["records"] if item["kind"] == "evidence"]
            self.assertEqual([entry["notes"] for entry in evidence], [note])
            self.assertEqual(report["session_id"], flow.sid)
            return receipt, report

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(diagnose, self.flow, "Synthetic observation A")
            second = workers.submit(diagnose, other, "Synthetic observation B")
            first_receipt, first_report = first.result()
            second_receipt, second_report = second.result()
        self.assertNotEqual(first_receipt["event_id"], second_receipt["event_id"])
        self.assertNotEqual(first_report["report_id"], second_report["report_id"])
        self.flow.error("GET", self.path + "/pending", 404, "NOT_FOUND", params={"event_id": second_receipt["event_id"]})
        other.call("GET", other.path + "/artifacts/" + first_report["json_artifact_id"], 404, user=True)


if __name__ == "__main__":
    unittest.main()
