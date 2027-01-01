import asyncio
from contextlib import suppress
import re
from time import monotonic

import anyio
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from ..domain.constraints import VERSION, canonical
from ..schemas.api import SnapshotChanged, WaitRequest, WaitResult
from ..workflow.delivery import Delivery
from ..workflow.sessions import Workflow


class Changes:
    """A wakeup for readers. The durable queue and SSE cursor remain in SQLite."""

    def __init__(self):
        self.event = asyncio.Event()

    def notify(self) -> None:
        previous, self.event = self.event, asyncio.Event()
        previous.set()


async def wait_http(request: Request, delivery: Delivery, changes: Changes, sid: str, body: WaitRequest) -> WaitResult:
    active = await run_in_threadpool(delivery.start_wait, sid, body)
    if isinstance(active, WaitResult):
        return active

    async def disconnected():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    disconnect = asyncio.create_task(disconnected())
    completed = False
    try:
        while True:
            pulse = changes.event
            if disconnect.done():
                result = await run_in_threadpool(delivery.step_wait, sid, active, cancel=True)
            else:
                result = await run_in_threadpool(delivery.step_wait, sid, active)
            if result is not None:
                completed = True
                return result
            wake = asyncio.create_task(pulse.wait())
            try:
                await asyncio.wait((disconnect, wake), timeout=max(0, active.monotonic_deadline - monotonic()),
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                wake.cancel()
                with suppress(asyncio.CancelledError):
                    await wake
    finally:
        disconnect.cancel()
        if not completed:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(delivery.step_wait, sid, active, cancel=True)
        with suppress(asyncio.CancelledError):
            await disconnect


def notices(workflow: Workflow, sid: str, cursor: int | None, *, invalid: bool = False):
    with workflow.transaction() as repo:
        session = repo.session(sid)
        last = repo.db.execute("SELECT max(sequence) AS seq FROM notifications WHERE session_id=?", (sid,)).fetchone()["seq"]
        if invalid or (cursor is not None and cursor != 0 and not repo.db.execute(
            "SELECT 1 FROM notifications WHERE session_id=? AND sequence=?", (sid, cursor),
        ).fetchone()):
            return "resync_required", [(last, session["revision"])]
        if cursor is None:
            return "snapshot_changed", [(last, session["revision"])]
        rows = repo.db.execute(
            "SELECT sequence,revision FROM notifications WHERE session_id=? AND sequence>? ORDER BY sequence LIMIT 100",
            (sid, cursor),
        ).fetchall()
        return "snapshot_changed", [(row["sequence"], row["revision"]) for row in rows]


async def sse(workflow: Workflow, changes: Changes, sid: str, cursor_header: str | None, expires: float):
    cursor, invalid = None, False
    if cursor_header is not None:
        if re.fullmatch(r"[0-9]{1,19}", cursor_header) and int(cursor_header) < 2**63:
            cursor = int(cursor_header)
        else:
            invalid = True
    while workflow.clock() < expires:
        pulse = changes.event
        kind, entries = await run_in_threadpool(notices, workflow, sid, cursor, invalid=invalid)
        if entries:
            for sequence, revision in entries:
                data = canonical(SnapshotChanged(**VERSION, session_id=sid, session_revision=revision))
                yield f"id: {sequence}\nevent: {kind}\ndata: {data}\n\n"
                cursor = sequence
            if kind == "resync_required":
                return
            continue
        try:
            await asyncio.wait_for(pulse.wait(), timeout=min(10, max(0.01, expires - workflow.clock())))
        except TimeoutError:
            yield ": keep-alive\n\n"
