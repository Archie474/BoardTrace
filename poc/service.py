"""Single-worker, loopback-only BoardTrace communication experiment."""

import argparse
import asyncio
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

ROOT = Path(__file__).resolve().parent
PORT = 8765
LEASE_SEC = 120
LABEL = "boardtrace-t00"
DemoText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class Publish(BaseModel):
    title: DemoText


class Feedback(BaseModel):
    kind: Literal["interim_consultation", "stage_submission"]
    value: float = Field(allow_inf_nan=False)
    question: DemoText


class WaitInput(BaseModel):
    wait_id: UUID
    wait_sec: float = Field(default=20, ge=0, le=90)


class Commit(BaseModel):
    claim_id: UUID
    summary: DemoText


@dataclass
class Wait:
    wait_id: UUID
    deadline: float
    status: str = "WAIT_ACTIVE"


class LocalRequests:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if scope["method"] == "POST":
            allowed = f"http://{headers.get('host')}"
            media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            if headers.get("origin") not in (None, allowed) or media_type != "application/json":
                response = JSONResponse({"detail": "Use a same-origin JSON request"}, status_code=403)
                await response(scope, receive, send)
                return

        async def response_headers(message: Message):
            if message["type"] == "http.response.start":
                response = MutableHeaders(scope=message)
                response["Cache-Control"] = "no-store"
                response["X-Content-Type-Options"] = "nosniff"
                response["Content-Security-Policy"] = (
                    "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
                )
            await send(message)

        await self.app(scope, receive, response_headers)


def event_view(row: sqlite3.Row, now: float) -> dict:
    if row["committed_at"] is not None:
        status = "COMMITTED"
    elif row["lease_until"] is not None and row["lease_until"] > now:
        status = "ANALYZING"
    else:
        status = "QUEUED"
    return {
        "event_id": row["event_id"],
        **json.loads(row["payload"]),
        "status": status,
        "submitted_at": row["submitted_at"],
        "begun_at": row["begun_at"],
        "lease_until": row["lease_until"],
        "committed_at": row["committed_at"],
        "summary": row["summary"],
        "recovery_instruction": (
            f"调用 demo_pending 找回事件 {row['event_id']}，确认状态后再调用 demo_begin。"
        ),
    }


def create_app(database: Path) -> FastAPI:
    database.parent.mkdir(parents=True, exist_ok=True)

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(database)
        conn.row_factory = sqlite3.Row
        return conn

    with closing(connect()) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS demo (
                id INTEGER PRIMARY KEY CHECK (id = 1), title TEXT, published_at REAL
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY, payload TEXT NOT NULL, submitted_at REAL NOT NULL,
                claim_id TEXT, begun_at REAL, lease_until REAL, committed_at REAL, summary TEXT
            );
            """
        )

    def events(*, pending_only: bool = False, submitted_before: float = float("inf")) -> list[dict]:
        with closing(connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE submitted_at <= ? ORDER BY rowid", (submitted_before,)
            ).fetchall()
        now = time.time()
        views = [event_view(row, now) for row in rows]
        return [event for event in views if event["status"] == "QUEUED"] if pending_only else views

    def get_row(conn: sqlite3.Connection, event_id: UUID) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM events WHERE event_id = ?", (str(event_id),)).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown demo event")
        return row

    latest_wait: Wait | None = None
    app = FastAPI(title=LABEL, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalRequests)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    app.mount("/assets", StaticFiles(directory=ROOT / "web"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(ROOT / "web" / "index.html")

    @app.get("/health")
    def health():
        return {"service": LABEL, "status": "ok"}

    @app.post("/demo/publish")
    def publish(body: Publish):
        published_at = time.time()
        with closing(connect()) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO demo VALUES (1, ?, ?)", (body.title, published_at))
        return {"title": body.title, "published_at": published_at}

    @app.post("/demo/event", status_code=201)
    def submit(body: Feedback):
        event_id = uuid4()
        with closing(connect()) as conn, conn:
            conn.execute(
                "INSERT INTO events (event_id, payload, submitted_at) VALUES (?, ?, ?)",
                (str(event_id), body.model_dump_json(), time.time()),
            )
            result = event_view(get_row(conn, event_id), time.time())
        return result

    @app.get("/demo/events")
    def list_events():
        with closing(connect()) as conn:
            demo = conn.execute("SELECT title, published_at FROM demo WHERE id = 1").fetchone()
        wait = latest_wait
        return {
            "demo": dict(demo) if demo else None,
            "wait": {"status": wait.status, "deadline": wait.deadline} if wait else None,
            "server_now": time.time(),
            "events": events(),
        }

    @app.get("/demo/pending")
    def pending():
        return {"events": events(pending_only=True)}

    @app.post("/demo/wait")
    async def wait_for_event(body: WaitInput, request: Request):
        nonlocal latest_wait
        if latest_wait and latest_wait.status == "WAIT_ACTIVE":
            raise HTTPException(409, "A demo wait is already active")
        end = time.monotonic() + body.wait_sec
        wait = latest_wait = Wait(body.wait_id, time.time() + body.wait_sec)
        try:
            while wait.status == "WAIT_ACTIVE":
                if await request.is_disconnected():
                    wait.status = "CANCELLED"
                    break
                queued = await asyncio.to_thread(
                    events, pending_only=True, submitted_before=wait.deadline
                )
                if wait.status != "WAIT_ACTIVE":
                    break
                if queued:
                    wait.status = "EVENT_AVAILABLE"
                    return {"status": wait.status, "event": queued[0]}
                remaining = end - time.monotonic()
                if remaining <= 0:
                    wait.status = "TIMED_OUT"
                    break
                await asyncio.sleep(min(0.1, remaining))
        finally:
            if wait.status == "WAIT_ACTIVE":
                wait.status = "CANCELLED"
        return {
            "status": wait.status,
            "event": None,
            "recovery_instruction": "网页可继续提交。在 Codex 调用 demo_pending 找回事件。",
        }

    @app.post("/demo/wait/{wait_id}/cancel")
    async def cancel_wait(wait_id: UUID):
        if latest_wait and latest_wait.wait_id == wait_id and latest_wait.status == "WAIT_ACTIVE":
            latest_wait.status = "CANCELLED"
        return {"status": "acknowledged"}

    @app.post("/demo/event/{event_id}/begin")
    def begin(event_id: UUID):
        with closing(connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = get_row(conn, event_id)
            now = time.time()
            if event_view(row, now)["status"] != "QUEUED":
                raise HTTPException(409, "Event is already being analyzed or committed")
            claim_id = str(uuid4())
            conn.execute(
                "UPDATE events SET claim_id = ?, begun_at = ?, lease_until = ? WHERE event_id = ?",
                (claim_id, now, now + LEASE_SEC, str(event_id)),
            )
            result = event_view(get_row(conn, event_id), now)
        return {**result, "claim_id": claim_id}

    @app.post("/demo/event/{event_id}/commit")
    def commit(event_id: UUID, body: Commit):
        with closing(connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = get_row(conn, event_id)
            now = time.time()
            status = event_view(row, now)["status"]
            if row["claim_id"] != str(body.claim_id):
                raise HTTPException(409, "Claim does not match")
            if status == "COMMITTED" and row["summary"] == body.summary:
                return event_view(row, now)
            if status != "ANALYZING":
                raise HTTPException(409, "Claim expired or already committed with another summary")
            conn.execute(
                "UPDATE events SET committed_at = ?, summary = ? WHERE event_id = ?",
                (now, body.summary, str(event_id)),
            )
            result = event_view(get_row(conn, event_id), now)
        return result

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--database", type=Path, default=ROOT / ".runtime" / "demo.sqlite3")
    args = parser.parse_args()
    uvicorn.run(create_app(args.database), host="127.0.0.1", port=args.port, access_log=False)
