import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import httpx
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from boardtrace_mcp.server import ROUTES
from test_local_service import HEADERS, Scenario, TOKEN, VERSION, fixture, uid
from test_loopback import until


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        local = Path(self.enterContext(TemporaryDirectory()))
        database = local / "state.sqlite3"
        self.token_file = local / "agent-token"
        self.token_file.write_text(TOKEN, encoding="ascii")
        log = self.enterContext((local / "service.log").open("wb+"))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.port = reservation.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        process = subprocess.Popen([sys.executable, "-m", "boardtrace", "--port", str(self.port), "--database", str(database)],
                                   env={**os.environ, "BOARDTRACE_AGENT_TOKEN": TOKEN}, stdout=log, stderr=log)

        def stop():
            process.kill()
            process.wait(timeout=5)

        self.addCleanup(stop)
        self.http = self.enterContext(httpx.Client(base_url=self.origin, trust_env=False, timeout=4))

        def ready():
            self.assertIsNone(process.poll())
            try:
                return self.http.get("/api/v1/health", headers=HEADERS).status_code == 200
            except httpx.ConnectError:
                return False

        until(ready)
        self.flow = Scenario(self.http, self.origin)

    @asynccontextmanager
    async def bridge(self, *arguments):
        params = StdioServerParameters(command=sys.executable, args=[
            "-m", "boardtrace_mcp.server", "--port", str(self.port), "--token-file", str(self.token_file), *arguments,
        ])
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            yield session

    async def tool(self, session, name, args=None, code=None):
        result = await session.call_tool(name, args or {})
        self.assertEqual(result.isError, code is not None, result.structuredContent)
        data = result.structuredContent
        self.assertEqual(data["schema_version"], "1.0")
        if code:
            self.assertEqual(data["code"], code)
        self.assertNotIn(TOKEN, str(data))
        self.assertNotIn(str(self.token_file), str(data))
        return data

    async def state(self, state):
        for _ in range(100):
            wait = self.flow.view()["wait"]
            if wait["state"] == state:
                return wait
            await asyncio.sleep(0.03)
        self.fail(f"Server did not enter {state}")

    async def test_discovery_and_contract_errors(self):
        async with self.bridge() as mcp:
            self.assertEqual({tool.name for tool in (await mcp.list_tools()).tools}, set(ROUTES))
            await self.tool(mcp, "get_service_status")
            capabilities = await self.tool(mcp, "get_service_capabilities")
            self.assertEqual(capabilities, dict(VERSION, serial_capture=False, firmware_project=False))
            await self.tool(mcp, "get_session", {"sid": "../outside"}, "INVALID_REQUEST")
            await self.tool(mcp, "create_session", dict(VERSION, schema_version="2.0"), "VERSION_MISMATCH")
            f = self.flow
            f.create()
            await self.tool(mcp, "get_latest_report", {"sid": f.sid}, "NOT_FOUND")
            await self.tool(mcp, "read_eda_project", {"sid": f.sid}, "NOT_SUPPORTED")
            result = await self.tool(mcp, "lookup_knowledge", dict(VERSION, query="mock", tags=[], available_instruments=[],
                                                                  data_mode="mock"))
            self.assertEqual([item["rule_id"] for item in result["rules"]], ["MOCK-FIXTURE-001"])

    async def test_knowledge_search_and_calculation_use_local_contracts(self):
        query = dict(VERSION, query="noninverting", module="opamp_noninverting", tags=["opamp"],
                     available_instruments=["multimeter"], data_mode="real")
        context = dict(query, topology={"feedback": "negative"}, power_state="UNKNOWN")
        calculation = dict(VERSION, calculator_id="noninv_gain_with_reference", data_mode="real", inputs={
            "vin": {"value": 1500, "unit": "mV"}, "vref": {"value": 1, "unit": "V"},
            "rf": {"value": 10, "unit": "kohm"}, "rg": {"value": 10, "unit": "kohm"},
        })
        async with self.bridge() as mcp:
            legacy = await self.tool(mcp, "lookup_knowledge", query)
            self.assertEqual(set(legacy), {"schema_version", "rules", "sources"})
            result = await self.tool(mcp, "lookup_knowledge_context", context)
            self.assertEqual(result, self.flow.okay("POST", "/knowledge/search/context", json=context))
            self.assertIn("topology.feedback:negative", result["matches"][0]["matched_on"])
            self.assertEqual(result["rules"][0]["normal_model"]["calculator_id"], calculation["calculator_id"])
            derived = await self.tool(mcp, "calculate_circuit", calculation)
            self.assertEqual(derived, self.flow.okay("POST", "/knowledge/calculate", json=calculation))
            self.assertEqual(derived["values"]["vout"]["value"], 2.0)
            self.assertEqual(derived["status"], "missing_input")
            self.assertEqual(derived["applicability"], "unknown")
            await self.tool(mcp, "calculate_circuit", dict(calculation, calculator_id="arbitrary_formula"), "INVALID_REQUEST")
        response = self.http.post("/api/v1/knowledge/calculate", headers={"X-BoardTrace-Schema-Version": "1.0"}, json=calculation)
        self.assertEqual(response.status_code, 401)

    async def test_publish_wait_begin_commit_and_late_recovery(self):
        f = self.flow
        async with self.bridge("--host-timeout-sec", "60") as mcp:
            created = await self.tool(mcp, "create_session", dict(VERSION, request_id=uid(), user_request="mock PCB", data_mode="mock"))
            f.sid = created["session"]["session_id"]
            f.path = "/sessions/" + f.sid
            ticket = await self.tool(mcp, "issue_workspace_ticket", {"sid": f.sid})
            context = f.okay("POST", "/browser/exchange", user=True, json=dict(VERSION, ticket=ticket["ticket"]))
            f.browser["X-BoardTrace-CSRF"] = context["csrf_token"]
            publish = dict(VERSION, sid=f.sid, request_id=uid(), expected_session_revision=0, plan=f.plan())
            published = await self.tool(mcp, "publish_stage", publish)
            self.assertEqual(published, await self.tool(mcp, "publish_stage", publish))
            waiting = asyncio.create_task(self.tool(mcp, "wait_for_feedback", {"sid": f.sid, "desired_wait_sec": 4}))
            self.assertEqual((await self.state("WAIT_ACTIVE"))["timeout_source"], "project_verified")
            feedback = f.feedback("consultation", results=[])
            receipt = f.submit(feedback)
            grant = (await asyncio.wait_for(waiting, 6))["grant"]
            self.assertEqual(grant["event"]["event_id"], receipt["event_id"])
            self.assertIsNone(f.view()["begin_ack_at"])
            action = dict(f.claim_action(grant["claim"]), sid=f.sid)
            ack = await self.tool(mcp, "begin_analysis", action)
            self.assertEqual(ack["begin_ack_at"], f.view()["begin_ack_at"])
            analysis = f.analysis(grant, outcome="advice_only")
            committed = await self.tool(mcp, "commit_analysis", analysis)
            self.assertEqual(committed, await self.tool(mcp, "commit_analysis", analysis))
            self.assertEqual(f.view()["phase"], "INTAKE")
            timeout = await self.tool(mcp, "wait_for_feedback", {"sid": f.sid, "desired_wait_sec": .12})
            self.assertEqual(timeout["outcome"], "timeout")
            complete = f.feedback()
            late = f.submit(complete)
            self.assertEqual(late["manual_resume_required"], "yes")
            self.assertEqual(f.okay("POST", f.path + "/events", user=True, json=complete), late)
        async with self.bridge() as reopened:
            pending = await self.tool(reopened, "get_pending_feedback", {"sid": f.sid, "event_id": late["event_id"]})
            self.assertEqual(pending["items"][0]["feedback"]["event_type"], "intake_submission")
            claim = await self.tool(reopened, "claim_feedback", dict(f.claim_body(late["event_id"]), sid=f.sid))
            self.assertEqual(claim["evidence"]["evidence_snapshot_id"], late["evidence_snapshot_id"])
            await self.tool(reopened, "begin_analysis", dict(f.claim_action(claim["claim"]), sid=f.sid))
            await self.tool(reopened, "commit_analysis", f.analysis(claim))

    async def test_cancel_and_short_verified_budget(self):
        f = self.flow
        f.create()
        f.publish(f.plan())
        async with self.bridge("--host-timeout-sec", "4") as mcp:
            answer = await self.tool(mcp, "wait_for_feedback", {"sid": f.sid, "desired_wait_sec": 20})
            self.assertEqual(answer["outcome"], "manual_required")
        async with self.bridge() as mcp:
            task = asyncio.create_task(mcp.call_tool("wait_for_feedback", {"sid": f.sid}))
            active = await self.state("WAIT_ACTIVE")
            self.assertEqual(active["effective_wait_sec"], 20)
            await mcp.send_notification(types.ClientNotification(
                types.CancelledNotification(params=types.CancelledNotificationParams(requestId=1, reason="integration test")),
            ))
            with self.assertRaises(McpError):
                await asyncio.wait_for(task, 5)
            await self.state("WAIT_INACTIVE")
        receipt = f.submit(f.feedback())
        async with self.bridge() as reopened:
            event = await self.tool(reopened, "get_pending_feedback", {"sid": f.sid})
            self.assertEqual(event["items"][0]["event_id"], receipt["event_id"])

    async def test_mock_circuit_pages_use_authorized_snapshot(self):
        f = self.flow
        f.create()
        upload = f.upload(json.dumps(fixture("design-knowledge")["circuit"]).encode()).json()
        async with self.bridge() as mcp:
            imported = await self.tool(mcp, "import_project", dict(
                f.mutation(source="uploaded_export", authorization_id=None, artifact_id=upload["artifact_id"],
                           confirmed_board_revision="synthetic-v1"), sid=f.sid,
            ))
            snapshot = imported["project"]["snapshot_id"]
            query = {"sid": f.sid, "snapshot_id": snapshot}
            full = await self.tool(mcp, "read_eda_project", query)
            first = await self.tool(mcp, "read_eda_project", dict(query, section="pins", limit=1))
            self.assertEqual(first["counts"]["pins"], len(full["pins"]))
            self.assertEqual(first["items"], full["pins"][:1])
            remaining = await self.tool(mcp, "read_eda_project", dict(query, section="pins", offset=first["next_offset"]))
            self.assertEqual(remaining["items"], full["pins"][1:])
            self.assertEqual(first["data_mode"], "mock")
