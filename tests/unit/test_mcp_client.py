from importlib.metadata import version
import unittest
from uuid import uuid4

import httpx

from boardtrace.schemas.api import Health, WaitRequest, WaitResult
from boardtrace_mcp.launcher import Connection
from boardtrace_mcp.service_client import ServiceClient, ServiceError

TOKEN = "sensitive-test-" + uuid4().hex


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_requests_stay_local_and_only_idempotent_reads_retry(self):
        calls = []

        def server(request):
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ConnectError("fault injection", request=request)
            return httpx.Response(200, json={
                "schema_version": "1.0", "service": "boardtrace", "service_version": version("boardtrace"),
                "server_now": "2027-01-01T00:00:00Z", "status": "ready",
            })

        async with ServiceClient(8765, TOKEN, transport=httpx.MockTransport(server)) as client:
            self.assertEqual((await client.health()).status, "ready")
        self.assertEqual(len(calls), 2)
        for request in calls:
            self.assertEqual(str(request.url), "http://127.0.0.1:8765/api/v1/health")
            self.assertNotIn("Authorization", request.headers)

        calls.clear()

        def disconnect(request):
            calls.append(request)
            raise httpx.ReadError("fault injection", request=request)

        async with ServiceClient(8765, TOKEN, transport=httpx.MockTransport(disconnect)) as client:
            with self.assertRaises(ServiceError) as result:
                await client.request("POST", "sessions/123/wait", WaitResult)
            self.assertEqual(result.exception.error.code, "SERVICE_UNAVAILABLE")
        self.assertEqual(len(calls), 1)

    async def test_redirect_and_raw_error_data_are_never_returned(self):
        calls = []

        def server(request):
            calls.append(request)
            if request.url.path.endswith("/health"):
                return httpx.Response(302, headers={"Location": "http://example.invalid"})
            return httpx.Response(409, json={
                "schema_version": "1.0", "code": "STALE_PLAN", "message": TOKEN, "retryable": False,
                "details": [{"field": "plan_version", "reason": "stale_plan"}, {"field": "token", "reason": TOKEN}],
                "current_revision": 12,
            })

        async with ServiceClient(8765, TOKEN, transport=httpx.MockTransport(server)) as client:
            with self.assertRaises(ServiceError):
                await client.health()
            with self.assertRaises(ServiceError) as failure:
                await client.request("GET", "sessions/test", Health)
        self.assertEqual(len(calls), 2)
        error = failure.exception.error
        self.assertEqual(error.current_revision, 12)
        self.assertEqual(error.code, "STALE_PLAN")
        self.assertEqual([detail.field for detail in error.details], ["plan_version"])
        self.assertNotIn(TOKEN, error.model_dump_json())

    def test_outer_wait_budget_honors_conservative_limit_and_host_margin(self):
        for timeout, wait, http in ((None, 20, 24), (4, 0, 2), (12, 2, 6), (60, 45, 49)):
            with self.subTest(timeout=timeout):
                config = Connection(host_timeout_sec=timeout)
                request = WaitRequest(schema_version="1.0", owner_instance=str(uuid4()), wait_id=str(uuid4()),
                                      desired_wait_sec=90, host_timeout_sec=timeout,
                                      host_timeout_source="unknown" if timeout is None else "project_verified")
                self.assertEqual(config.wait_budget(request), wait)
                self.assertEqual(config.wait_timeout(request), http)
