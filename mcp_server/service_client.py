"""Bounded, typed access to BoardTrace's loopback HTTP API."""

from importlib.metadata import version
import logging
import re
from typing import TypeVar

import anyio
import httpx
from pydantic import BaseModel, ValidationError

from boardtrace.schemas.api import Error, ErrorCode, ErrorDetail, Health, SessionPage
from boardtrace.schemas.common import SCHEMA_VERSION

APP_VERSION = version("boardtrace")
VERSION = {"schema_version": SCHEMA_VERSION}
HEADER = "X-BoardTrace-Schema-Version"
MAX_HTTP_BYTES = 8 * 1024 * 1024
Model = TypeVar("Model", bound=BaseModel)
logger = logging.getLogger("boardtrace_mcp")


class ServiceError(Exception):
    def __init__(self, error: Error):
        super().__init__(error.code)
        self.error = error


def problem(code: ErrorCode, message: str, *, retryable=False, details=None) -> ServiceError:
    return ServiceError(Error(**VERSION, code=code, message=message, retryable=retryable,
                              details=details or [], current_revision=None))


def invalid_input(error: ValidationError) -> ServiceError:
    details = [
        ErrorDetail(field=".".join(str(part) for part in item["loc"] if not isinstance(part, str)
                                   or re.fullmatch(r"[\w.-]{1,80}", part, flags=re.ASCII))[:240] or None,
                    reason=item["type"])
        for item in error.errors(include_input=False, include_context=False, include_url=False)[:8]
    ]
    if any(item.field == "schema_version" or (item.field or "").endswith(".schema_version") for item in details):
        return problem("VERSION_MISMATCH", "BoardTrace supports schema_version 1.0.", details=details)
    return problem("INVALID_REQUEST", "Tool arguments failed BoardTrace validation.", details=details)


ERROR_TEXT = {
    "NOT_SUPPORTED": "This adapter is unavailable. Use a clearly labeled mock snapshot where supported.",
    "UNAUTHENTICATED": "BoardTrace credential is missing or did not match. Check the running service and token source.",
    "FORBIDDEN": "The service denied this operation.",
    "CLAIM_EXPIRED": "Read the current event and claim it again with a new request_id before analysis.",
    "WAIT_ALREADY_ACTIVE": "Another wait is active. Check current wait or pending feedback before retrying.",
    "SAFETY_BLOCKED": "The service requires explicit browser user safety review before continuing.",
    "STALE_PLAN": "Get the current plan and review the old evidence binding.",
    "STALE_PROJECT": "Get the current project revision and review the evidence binding.",
    "STALE_SESSION": "Get the current session revision before retrying.",
    "VERSION_MISMATCH": "The service and tool do not agree on the wire version.",
    "EDA_NOT_AVAILABLE": "The service could not reach the authorized EDA adapter.",
    "EDA_PARTIAL_DATA": "Available EDA data was insufficient for this operation.",
}


class ServiceClient:
    def __init__(self, port: int, token: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self.origin = f"http://127.0.0.1:{port}"
        self._token = token
        self._client = httpx.AsyncClient(
            base_url=self.origin + "/api/v1/", headers={HEADER: SCHEMA_VERSION, "Accept": "application/json",
                                                         "Accept-Encoding": "identity"},
            follow_redirects=False, trust_env=False, transport=transport,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self._client.aclose()

    async def health(self) -> Health:
        try:
            result = await self.request("GET", "health", Health, authenticated=False, timeout=2.5, retry=True)
        except ServiceError as error:
            if error.error.code == "MCP_TIMEOUT":
                raise problem("MCP_TIMEOUT", "BoardTrace health check timed out. Start FastAPI and verify its local port.",
                              retryable=True) from None
            raise
        if result.service_version != APP_VERSION:
            raise problem("VERSION_MISMATCH", "Start FastAPI and MCP from the same BoardTrace installation.")
        if result.status != "ready":
            raise problem("SERVICE_UNAVAILABLE", "BoardTrace is not ready. Check server startup.", retryable=True)
        return result

    async def check(self) -> Health:
        health = await self.health()
        await self.request("GET", "sessions", SessionPage, params={"limit": 1}, timeout=2.5, retry=True)
        return health

    async def request(self, method: str, route: str, result: type[Model], *, payload: BaseModel | None = None,
                      params=None, authenticated=True, timeout: float = 5, retry: bool = False) -> Model:
        headers = {"Authorization": "Bearer " + self._token} if authenticated else {}
        body = payload.model_dump(mode="json") if payload is not None else None
        try:
            with anyio.fail_after(timeout):
                for attempt in range(2 if retry else 1):
                    try:
                        async with self._client.stream(method, route, json=body, params=params, headers=headers,
                                                       timeout=httpx.Timeout(timeout, connect=min(1.0, timeout))) as response:
                            data = bytearray()
                            async for part in response.aiter_bytes(chunk_size=64 * 1024):
                                data.extend(part)
                                if len(data) > MAX_HTTP_BYTES:
                                    raise problem("PAYLOAD_TOO_LARGE", "Service response is too large. Use a smaller query or page.")
                            status = response.status_code
                            if status in {502, 503, 504} and retry and attempt == 0:
                                await anyio.sleep(0.12)
                                continue
                            if not response.is_success:
                                raise self._service_error(status, data)
                            if response.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                                raise problem("VERSION_MISMATCH", "Unexpected response from the configured BoardTrace port.")
                            return result.model_validate_json(bytes(data))
                    except (httpx.ConnectError, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError):
                        if not retry or attempt:
                            raise
                        await anyio.sleep(0.12)
        except (TimeoutError, httpx.TimeoutException):
            raise problem("MCP_TIMEOUT", "The local request reached its deadline. Check current state before retrying.",
                          retryable=True) from None
        except httpx.RequestError:
            raise problem("SERVICE_UNAVAILABLE", "Start the independent BoardTrace FastAPI service and retry.",
                          retryable=True) from None
        except ValidationError:
            raise problem("VERSION_MISMATCH", "The service response did not match the BoardTrace contract.") from None
        raise AssertionError("HTTP retry loop exhausted")

    @staticmethod
    def _service_error(status: int, data: bytearray) -> ServiceError:
        try:
            error = Error.model_validate_json(bytes(data))
        except ValidationError:
            return problem("SERVICE_UNAVAILABLE" if status >= 500 else "VERSION_MISMATCH",
                           f"BoardTrace call returned HTTP {status} without a valid error.", retryable=status >= 500)
        # REST diagnostics can come from adapters. Forward typed codes and revisions, leaving raw errors at the service.
        details = [
            item for item in error.details
            if item.field and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", item.field)
            and re.fullmatch(r"[a-z_]{1,80}|Supported version: 1\.0", item.reason)
        ]
        message = ERROR_TEXT.get(error.code, f"BoardTrace rejected the operation ({error.code}).")
        return ServiceError(error.model_copy(update={"message": message, "details": details}))
