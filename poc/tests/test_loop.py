import asyncio
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from uuid import uuid4

import httpx
from mcp import ClientSession, McpError, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from poc.service import LABEL, ROOT


class LoopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        runtime = ROOT / ".runtime"
        runtime.mkdir(exist_ok=True)
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=runtime))
        self.database = Path(directory) / "test.sqlite3"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.http = await self.enterAsyncContext(
            httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}", trust_env=False)
        )
        self.start_service()
        await self.ready()

    def start_service(self):
        self.service = subprocess.Popen(
            [
                sys.executable, "-m", "poc.service",
                "--port", str(self.port), "--database", str(self.database),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop_service, self.service)

    @staticmethod
    def stop_service(service):
        if service.poll() is None:
            service.terminate()
        service.wait(timeout=5)

    async def ready(self):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if self.service.poll() is not None:
                self.fail(f"Service exited during startup ({self.service.returncode})")
            try:
                response = await self.http.get("/health")
                if response.is_success:
                    self.assertEqual(response.json()["service"], LABEL)
                    return
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.05)
        self.fail("Service did not start")

    @asynccontextmanager
    async def mcp(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "poc.mcp_server"],
            env={**os.environ, "BOARDTRACE_POC_PORT": str(self.port)},
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            yield session

    async def tool(self, session, name, **arguments):
        result = await session.call_tool(name, arguments)
        self.assertFalse(result.isError, result)
        self.assertIsNotNone(result.structuredContent)
        return result.structuredContent

    async def state(self, status):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            page = (await self.http.get("/demo/events")).raise_for_status().json()
            if page["wait"] and page["wait"]["status"] == status:
                return page
            await asyncio.sleep(0.025)
        self.fail(f"Service did not reach {status}: {page}")

    async def submit(self, kind="interim_consultation"):
        response = await self.http.post(
            "/demo/event", json={"kind": kind, "value": -0.125, "question": "模拟：电压波动？"}
        )
        self.assertEqual(response.status_code, 201)
        return response.json()

    async def test_stdio_default_wait_and_analysis_receipts(self):
        async with self.mcp() as session:
            tools = await session.list_tools()
            self.assertEqual(
                {tool.name for tool in tools.tools},
                {"demo_publish", "demo_wait", "demo_pending", "demo_begin", "demo_commit"},
            )
            await self.tool(session, "demo_publish", title="最小闭环")
            waiting = asyncio.create_task(self.tool(session, "demo_wait"))
            page = await self.state("WAIT_ACTIVE")
            self.assertGreater(page["wait"]["deadline"] - page["server_now"], 17)
            self.assertIn("BoardTrace", (await self.http.get("/")).text)
            self.assertIn("renderEvents", (await self.http.get("/assets/demo.js")).text)
            submitted = await self.submit()
            result = await waiting
            self.assertEqual(result, {"status": "EVENT_AVAILABLE", "event": submitted})
            self.assertEqual((await self.state("EVENT_AVAILABLE"))["events"][0]["status"], "QUEUED")
            event_id = submitted["event_id"]
            begin = await self.tool(session, "demo_begin", event_id=event_id)
            self.assertEqual(begin["status"], "ANALYZING")
            self.assertEqual((await self.state("EVENT_AVAILABLE"))["events"][0]["status"], "ANALYZING")
            duplicate = await self.http.post(f"/demo/event/{event_id}/begin", json={})
            self.assertEqual(duplicate.status_code, 409)
            claim = {"event_id": event_id, "claim_id": begin["claim_id"], "summary": "模拟完成"}
            commit = await self.tool(session, "demo_commit", **claim)
            self.assertEqual(commit["status"], "COMMITTED")
            self.assertEqual(commit, await self.tool(session, "demo_commit", **claim))
            self.assertEqual((await self.state("EVENT_AVAILABLE"))["events"][0]["status"], "COMMITTED")
            self.assertEqual((await self.tool(session, "demo_pending"))["events"], [])

    async def test_short_service_timeout_then_late_submission_survives_restarts(self):
        async with self.mcp() as session:
            started = time.monotonic()
            result = await self.tool(session, "demo_wait", wait_sec=0.35)
            elapsed = time.monotonic() - started
            self.assertEqual(result["status"], "TIMED_OUT")
            self.assertGreaterEqual(elapsed, 0.35)
            self.assertLess(elapsed, 3)
            self.assertIsNone(result["event"])
        await self.state("TIMED_OUT")
        submitted = await self.submit("stage_submission")
        self.stop_service(self.service)
        self.start_service()
        await self.ready()
        async with self.mcp() as reopened:
            self.assertEqual((await self.tool(reopened, "demo_pending"))["events"], [submitted])

    async def test_client_deadline_and_late_feedback(self):
        args = {"wait_id": str(uuid4()), "wait_sec": 10}
        with self.assertRaises(httpx.ReadTimeout):
            await self.http.post("/demo/wait", json=args, timeout=0.65)
        await self.state("CANCELLED")
        submitted = await self.submit()
        async with self.mcp() as reopened:
            self.assertEqual((await self.tool(reopened, "demo_pending"))["events"], [submitted])

    async def test_mcp_cancel_notification_and_new_client(self):
        async with self.mcp() as session:
            call = asyncio.create_task(session.call_tool("demo_wait", {"wait_sec": 10}))
            await self.state("WAIT_ACTIVE")
            overlap = await self.http.post(
                "/demo/wait", json={"wait_id": str(uuid4()), "wait_sec": 1}
            )
            self.assertEqual(overlap.status_code, 409)
            # Initialization used request ID 0. This first call uses request ID 1.
            cancellation = types.CancelledNotificationParams(requestId=1, reason="T00 test")
            await session.send_notification(types.ClientNotification(
                types.CancelledNotification(params=cancellation)
            ))
            with self.assertRaisesRegex(McpError, "Request cancelled"):
                await asyncio.wait_for(call, timeout=4)
            await self.state("CANCELLED")
        submitted = await self.submit()
        async with self.mcp() as reopened:
            self.assertEqual((await self.tool(reopened, "demo_pending"))["events"], [submitted])

    async def test_expired_claim_is_recoverable(self):
        submitted = await self.submit()
        event_id = submitted["event_id"]
        route = f"/demo/event/{event_id}"
        claim = (await self.http.post(f"{route}/begin", json={})).raise_for_status().json()
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute("UPDATE events SET lease_until = 0 WHERE event_id = ?", (event_id,))
        pending = (await self.http.get("/demo/pending")).raise_for_status().json()["events"]
        self.assertEqual([event["event_id"] for event in pending], [event_id])
        newer = (await self.http.post(f"{route}/begin", json={})).raise_for_status().json()
        self.assertNotEqual(newer["claim_id"], claim["claim_id"])
        stale = await self.http.post(
            f"{route}/commit", json={"claim_id": claim["claim_id"], "summary": "stale"}
        )
        self.assertEqual(stale.status_code, 409)

    async def test_only_same_origin_json_and_valid_demo_data(self):
        payload = {"kind": "stage_submission", "value": 0, "question": "模拟零值"}
        blocked = await self.http.post("/demo/event", json=payload, headers={"Origin": "http://else.test"})
        self.assertEqual(blocked.status_code, 403)
        invalid = await self.http.post("/demo/event", json={**payload, "question": "  "})
        self.assertEqual(invalid.status_code, 422)
        invalid_host = await self.http.get("/health", headers={"Host": "else.test"})
        self.assertEqual(invalid_host.status_code, 400)
        valid = await self.http.post("/demo/event", json=payload)
        self.assertEqual(valid.status_code, 201)
        self.assertEqual(valid.json()["value"], 0)


if __name__ == "__main__":
    unittest.main()
