from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

import httpx

from test_local_service import HEADERS, TOKEN, VERSION, Scenario, uid


def until(check, timeout=6):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := check():
            return result
        sleep(0.02)
    raise AssertionError("Timed out waiting for a loopback state change")


def sse_record(lines):
    fields = {}
    for line in lines:
        if not line:
            if fields:
                return int(fields["id"]), fields["event"], json.loads(fields["data"])
        elif not line.startswith(":"):
            key, _, value = line.partition(": ")
            fields[key] = value
    raise AssertionError("Missing SSE record")


class LoopbackService(unittest.TestCase):
    def setUp(self):
        local = self.enterContext(TemporaryDirectory())
        self.database = Path(local) / "service.sqlite3"
        self.log = self.enterContext((Path(local) / "server.log").open("wb+"))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.port = reservation.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.client = self.enterContext(httpx.Client(base_url=self.origin, trust_env=False, timeout=7))
        self.start()
        self.addCleanup(self.stop)
        self.flow = Scenario(self.client, self.origin)

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "boardtrace", "--port", str(self.port), "--database", str(self.database)],
            env={**os.environ, "BOARDTRACE_AGENT_TOKEN": TOKEN}, stdout=self.log, stderr=self.log,
        )

        def ready():
            if self.process.poll() is not None:
                raise AssertionError(self.log.name + " exited: " + Path(self.log.name).read_text(errors="replace"))
            try:
                return self.client.get("/api/v1/health", headers=HEADERS).status_code == 200
            except httpx.ConnectError:
                return False

        try:
            until(ready)
        except BaseException:
            self.stop()
            raise

    def stop(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=7)


class LoopbackTests(LoopbackService):
    def setUp(self):
        super().setUp()
        self.flow.create()
        self.flow.publish(self.flow.plan())

    @staticmethod
    def wait_body(seconds=5, host=None):
        return dict(VERSION, wait_id=uid(), owner_instance=uid(), desired_wait_sec=seconds,
                    host_timeout_sec=host, host_timeout_source="unknown" if host is None else "measured")

    def wait_state(self, state, wait_id):
        def matched():
            wait = self.flow.view()["wait"]
            return wait if wait["state"] == state and (wait_id is None or wait["wait_id"] == wait_id) else None
        return until(matched)

    def start_raw_wait(self, body):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=7)
        self.addCleanup(connection.close)
        connection.request("POST", "/api/v1" + self.flow.path + "/wait", json.dumps(body),
                           headers={**self.flow.agent, "Content-Type": "application/json"})
        self.wait_state("WAIT_ACTIVE", body["wait_id"])
        return connection

    def test_wait_disconnect_timeout_automatic_claim_and_late_feedback(self):
        f = self.flow
        path = f.path + "/wait"
        for body in (self.wait_body(host=4), self.wait_body(seconds=1e-10)):
            immediate = f.okay("POST", path, json=body)
            self.assertEqual(immediate["outcome"], "manual_required")
            self.assertIsNone(immediate["wait"]["deadline_at"])
        timed_out = self.wait_body(seconds=0.1)
        outcome = f.okay("POST", path, json=timed_out)
        self.assertEqual(outcome["outcome"], "timeout")
        self.assertEqual(outcome, f.okay("POST", path, json=timed_out))
        self.assertEqual(outcome["wait"]["timeout_source"], "conservative")

        interrupted = self.wait_body()
        raw = self.start_raw_wait(interrupted)
        f.error("POST", path, 409, "WAIT_ALREADY_ACTIVE", json=self.wait_body())
        raw.sock.shutdown(socket.SHUT_RDWR)
        raw.close()
        self.wait_state("WAIT_INACTIVE", None)
        self.assertEqual(f.okay("POST", path, json=interrupted)["outcome"], "cancelled")
        late = f.submit(f.feedback())
        self.assertEqual(late["manual_resume_required"], "yes")
        self.assertEqual(f.okay("GET", f.path + "/pending")["items"][0]["event_id"], late["event_id"])
        grant = f.claim(late["event_id"])
        f.begin(grant["claim"])
        f.okay("POST", f.path + "/analysis/commit", json=f.analysis(grant))

        automatic = self.wait_body()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(f.okay, "POST", path, json=automatic)
            self.wait_state("WAIT_ACTIVE", automatic["wait_id"])
            receipt = f.submit(f.feedback())
            response = pending.result(timeout=7)
        self.assertEqual(receipt["manual_resume_required"], "unknown")
        self.assertEqual(response["outcome"], "event")
        self.assertEqual(response["grant"]["claim"]["owner_instance"], automatic["owner_instance"])
        self.assertEqual(response["grant"]["evidence"]["evidence_snapshot_id"], receipt["evidence_snapshot_id"])
        self.assertNotEqual(f.view()["run_state"], "ANALYZING")

    def test_sse_replay_and_recovery_after_process_exit(self):
        f = self.flow
        path = "/api/v1" + f.path + "/stream?schema_version=1.0"
        with self.client.stream("GET", path) as stream:
            self.assertEqual(stream.status_code, 200)
            records = stream.iter_lines()
            first, kind, data = sse_record(records)
            self.assertEqual(kind, "snapshot_changed")
            self.assertEqual(data["session_revision"], f.view()["session_revision"])
            waiting = self.wait_body()
            raw = self.start_raw_wait(waiting)
            active, _, data = sse_record(records)
            self.assertGreater(active, first)
            self.assertEqual(data["session_revision"], f.view()["session_revision"])
            self.stop()
            raw.close()
        self.start()
        self.assertEqual(f.okay("POST", f.path + "/wait", json=waiting)["outcome"], "cancelled")
        received = f.submit(f.feedback())
        with self.client.stream("GET", path, headers={"Last-Event-ID": str(active)}) as stream:
            rows = stream.iter_lines()
            recovered, kind, _ = sse_record(rows)
            final, _, data = sse_record(rows)
        self.assertEqual(kind, "snapshot_changed")
        self.assertTrue(active < recovered < final)
        self.assertEqual(data["session_revision"], received["session_revision"])
        with self.client.stream("GET", path, headers={"Last-Event-ID": str(final + 5000)}) as stream:
            self.assertEqual(sse_record(stream.iter_lines()), (final, "resync_required", data))

        claimed = f.claim(received["event_id"])
        previous = f.begin(claimed["claim"])
        self.stop()
        self.start()
        f.error("POST", f.path + "/analysis/renew", 409, "CLAIM_EXPIRED", json=f.claim_action(previous))
        restored = f.claim(received["event_id"])
        self.assertEqual(restored["evidence"], claimed["evidence"])
        self.assertNotEqual(restored["claim"]["claim_id"], claimed["claim"]["claim_id"])
