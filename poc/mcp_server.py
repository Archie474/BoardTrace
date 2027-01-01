"""Python MCP SDK stdio bridge to the local T00 FastAPI service."""

import os
from typing import Annotated, Any
from uuid import UUID, uuid4

import anyio
import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import Field

from poc.service import LABEL, PORT as DEFAULT_PORT

PORT = int(os.getenv("BOARDTRACE_POC_PORT", str(DEFAULT_PORT)))
BASE_URL = f"http://127.0.0.1:{PORT}"
mcp = FastMCP(LABEL)


async def request(method: str, path: str, body: dict | None = None, timeout: float = 4) -> dict:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=timeout, trust_env=False) as client:
        try:
            health = await client.get("/health", timeout=2)
            health.raise_for_status()
            if health.json().get("service") != LABEL:
                raise RuntimeError("Unexpected service on the T00 port")
            response = await client.request(method, path, json=body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(f"Demo HTTP {exc.response.status_code}: {exc.response.text}") from exc
        except httpx.RequestError as exc:
            raise RuntimeError(f"{LABEL} at {BASE_URL}: {type(exc).__name__}") from exc
        return response.json()


@mcp.tool(structured_output=True)
async def demo_publish(title: str = "T00 模拟反馈") -> dict[str, Any]:
    """Publish the title of the demo in the local web page."""
    return await request("POST", "/demo/publish", {"title": title})


@mcp.tool(structured_output=True)
async def demo_wait(wait_sec: Annotated[float, Field(ge=0, le=90)] = 20) -> dict[str, Any]:
    """Wait up to wait_sec for the oldest queued event. Reading does not start analysis."""
    wait_id = uuid4()
    try:
        return await request(
            "POST", "/demo/wait", {"wait_id": str(wait_id), "wait_sec": wait_sec}, wait_sec + 4
        )
    except anyio.get_cancelled_exc_class():
        with anyio.move_on_after(1, shield=True):
            try:
                await request("POST", f"/demo/wait/{wait_id}/cancel", {}, timeout=1)
            except RuntimeError:
                pass
        raise


@mcp.tool(structured_output=True)
async def demo_pending() -> dict[str, Any]:
    """Read recoverable events from SQLite without beginning analysis."""
    return await request("GET", "/demo/pending")


@mcp.tool(structured_output=True)
async def demo_begin(event_id: UUID) -> dict[str, Any]:
    """Acknowledge analysis has started for this exact event. Keep the returned claim_id."""
    return await request("POST", f"/demo/event/{event_id}/begin", {})


@mcp.tool(structured_output=True)
async def demo_commit(event_id: UUID, claim_id: UUID, summary: str) -> dict[str, Any]:
    """Commit a short demo analysis receipt using the claim from demo_begin."""
    return await request(
        "POST", f"/demo/event/{event_id}/commit", {"claim_id": str(claim_id), "summary": summary}
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
