import json
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..adapters.easyeda.locations import locate
from ..domain.constraints import VERSION, Problem, not_found, utc
from ..graph.analysis import analyze
from ..knowledge.calculators import calculate
from ..knowledge.catalog import load_catalog
from ..knowledge.search import search
from ..reports.share import share_report, stored_report
from ..schemas.api import (
    AttachmentRequest, CaptureRequest, ClaimAction, ClaimRequest, CreateSession, GraphQuery, Health, ImportProject,
    KnowledgeQuery, PauseRequest, PublishPlan, ReleaseClaim, ReportRequest, WaitRequest,
)
from ..schemas.capabilities import Capabilities
from ..schemas.common import MAX_SAFE_INT, Code, Identifier
from ..schemas.knowledge import CalculationRequest, CalculationResult, KnowledgeContextQuery, KnowledgeContextResult
from ..schemas.local import BrowserContext, BrowserExchange, UserReviewRequest
from ..schemas.workflow import AnalysisResult, Draft, FeedbackEvent
from ..workflow.delivery import Delivery
from ..workflow.sessions import Workflow
from .events import Changes, sse, wait_http
from .security import Access, version_problem

logger = logging.getLogger("uvicorn.error")
Limit = Annotated[int, Query(ge=1, le=100)]
CursorQuery = Annotated[str | None, Query(max_length=256)]


def knowledge_catalog():
    try:
        return load_catalog()
    except (ValueError, OSError, ModuleNotFoundError) as exc:
        logger.error("Knowledge corpus unavailable type=%s", type(exc).__name__)
        raise Problem(503, "SERVICE_UNAVAILABLE", "The packaged knowledge corpus is unavailable.") from None


def attachment_type(media: str | None, content: bytes) -> str:
    signature = {
        "image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff", "image/webp": b"RIFF",
    }
    if media in signature and content.startswith(signature[media]):
        if media != "image/webp" or content[8:12] == b"WEBP":
            return media
    if media in {"application/json", "text/plain", "text/csv"} and content:
        try:
            decoded = content.decode("utf-8-sig")
            if "\x00" in decoded:
                raise ValueError("NUL in text")
            if media == "application/json":
                json.loads(decoded, parse_constant=reject_constant)
            return media
        except (ValueError, RecursionError):
            pass
    raise Problem(415, "UNSUPPORTED_MEDIA_TYPE", "Upload a supported raster image, JSON or UTF-8 text")


def reject_constant(value):
    raise ValueError("Non-finite JSON constant")


def router_for(workflow: Workflow, delivery: Delivery, access: Access, changes: Changes, service_version: str):
    router = APIRouter(prefix="/api/v1")

    @router.get("/health")
    def health():
        return Health(**VERSION, service="boardtrace", service_version=service_version,
                      status="ready", server_now=utc(workflow.clock()))

    @router.post("/sessions", status_code=201)
    def create(body: CreateSession, request: Request):
        access.agent(request)
        return workflow.create(body)

    @router.get("/sessions")
    def sessions(request: Request, limit: Limit = 50, cursor: CursorQuery = None):
        access.agent(request)
        return workflow.sessions(limit, cursor)

    @router.get("/sessions/{sid}")
    def session(sid: Identifier, request: Request):
        access.browser_or_agent(request, sid)
        return workflow.session(sid)

    @router.get("/sessions/{sid}/history")
    def history(sid: Identifier, request: Request, limit: Limit = 50, cursor: CursorQuery = None):
        access.browser_or_agent(request, sid)
        return workflow.history(sid, limit, cursor)

    @router.post("/sessions/{sid}/browser-access", status_code=201)
    def browser_access(sid: Identifier, request: Request):
        access.agent(request)
        return access.ticket(sid)

    @router.post("/browser/exchange")
    def exchange(body: BrowserExchange, request: Request, response: Response):
        return access.exchange(body, request, response)

    @router.get("/sessions/{sid}/browser-context")
    def browser_context(sid: Identifier, request: Request):
        browser = access.browser(request, sid)
        return BrowserContext(**VERSION, session_id=sid, csrf_token=browser.csrf, expires_at=utc(browser.expires))

    @router.post("/sessions/{sid}/reviews", status_code=201)
    def review(sid: Identifier, body: UserReviewRequest, request: Request):
        browser = access.browser(request, sid, write=True)
        return workflow.review(sid, browser.subject, body)

    @router.post("/sessions/{sid}/project/import")
    def import_project(sid: Identifier, body: ImportProject, request: Request):
        access.agent(request)
        return workflow.import_project(sid, body)

    @router.post("/sessions/{sid}/eda/capture")
    def capture(sid: Identifier, body: CaptureRequest, request: Request):
        access.agent(request)
        return workflow.capture_eda(sid, body)

    @router.get("/sessions/{sid}/circuit")
    def circuit(sid: Identifier, request: Request, snapshot_id: Identifier | None = None):
        access.agent(request)
        return workflow.circuit(sid, snapshot_id)

    @router.get("/sessions/{sid}/eda/locations")
    def locations(sid: Identifier, request: Request, snapshot_id: Identifier,
                  refdes: Code | None = None, pin_number: Code | None = None, net_id: Code | None = None):
        access.browser_or_agent(request, sid)
        return locate(workflow.circuit(sid, snapshot_id), refdes, pin_number, net_id)

    @router.post("/sessions/{sid}/graph/analyze")
    def graph(sid: Identifier, body: GraphQuery, request: Request):
        access.agent(request)
        return analyze(workflow.current_circuit(sid, body.snapshot_id, body.project_revision), body)

    @router.post("/knowledge/search")
    def knowledge(body: KnowledgeQuery, request: Request):
        access.agent(request)
        return search(body, knowledge_catalog())

    @router.post("/knowledge/search/context")
    def context_knowledge(body: KnowledgeContextQuery, request: Request) -> KnowledgeContextResult:
        access.agent(request)
        return search(body, knowledge_catalog())

    @router.post("/knowledge/calculate")
    def circuit_calculation(body: CalculationRequest, request: Request) -> CalculationResult:
        access.agent(request)
        return calculate(body, knowledge_catalog())

    @router.post("/sessions/{sid}/plans", status_code=201)
    def publish(sid: Identifier, body: PublishPlan, request: Request):
        access.agent(request)
        return workflow.publish(sid, body)

    @router.get("/sessions/{sid}/plans/current")
    def current_plan(sid: Identifier, request: Request):
        access.browser_or_agent(request, sid)
        return workflow.current_plan(sid)

    @router.get("/sessions/{sid}/drafts")
    def draft(sid: Identifier, request: Request):
        access.browser(request, sid)
        return workflow.draft(sid)

    @router.patch("/sessions/{sid}/drafts")
    def save_draft(sid: Identifier, body: Draft, request: Request):
        access.browser(request, sid, write=True)
        return workflow.save_draft(sid, body)

    @router.post("/sessions/{sid}/attachments", status_code=201)
    async def upload(sid: Identifier, request: Request, response: Response,
                     file: Annotated[UploadFile, File()], meta: Annotated[str, Form()]):
        browser = await run_in_threadpool(access.browser, request, sid, write=True)
        try:
            body = AttachmentRequest.model_validate_json(meta)
        except ValidationError as exc:
            if any(item["loc"] == ("schema_version",) and item["type"] == "literal_error" for item in exc.errors()):
                raise version_problem() from exc
            raise Problem(422, "INVALID_REQUEST", "Attachment metadata failed contract validation") from exc
        content = await file.read(workflow.settings.upload_limit + 1)
        if len(content) > workflow.settings.upload_limit:
            raise Problem(413, "PAYLOAD_TOO_LARGE", "Attachment exceeds the local limit")
        media = attachment_type(file.content_type, content)
        artifact, replayed = await run_in_threadpool(workflow.attach, sid, browser.subject, body, media, content)
        if replayed:
            response.status_code = 200
        return artifact

    @router.get("/sessions/{sid}/artifacts/{artifact_id}")
    def artifact(sid: Identifier, artifact_id: Identifier, request: Request, content: bool = False):
        access.browser_or_agent(request, sid)
        if set(request.query_params) - {"content"}:
            raise Problem(422, "INVALID_REQUEST", "Artifact requests accept only an ID and the content flag")
        item, data = workflow.artifact(sid, artifact_id, content)
        if data is None:
            return item
        disposition = "inline" if item.mime.startswith("image/") else "attachment"
        return Response(content=data, media_type=item.mime,
                        headers={"Content-Disposition": f'{disposition}; filename="{item.artifact_id}"'})

    @router.post("/sessions/{sid}/events", status_code=201)
    def submit(sid: Identifier, body: FeedbackEvent, request: Request, response: Response):
        access.browser(request, sid, write=True)
        receipt, replayed = workflow.submit(sid, body)
        if replayed:
            response.status_code = 200
        logger.info("feedback sid=%s event_id=%s stored=%s", sid, receipt.event_id, not replayed)
        return receipt

    @router.get("/sessions/{sid}/pending")
    def pending(sid: Identifier, request: Request, limit: Limit = 50, cursor: CursorQuery = None,
                event_id: Identifier | None = None):
        access.agent(request)
        delivery.reconcile()
        return workflow.pending(sid, limit, cursor, event_id)

    @router.post("/sessions/{sid}/wait")
    async def wait(sid: Identifier, body: WaitRequest, request: Request):
        access.agent(request)
        return await wait_http(request, delivery, changes, sid, body)

    @router.post("/sessions/{sid}/claims", status_code=201)
    def claim(sid: Identifier, body: ClaimRequest, request: Request):
        access.agent(request)
        return delivery.claim(sid, body)

    @router.post("/sessions/{sid}/analysis/begin")
    def begin(sid: Identifier, body: ClaimAction, request: Request):
        access.agent(request)
        return delivery.action(sid, body, "begin")

    @router.post("/sessions/{sid}/analysis/renew")
    def renew(sid: Identifier, body: ClaimAction, request: Request):
        access.agent(request)
        return delivery.action(sid, body, "renew")

    @router.post("/sessions/{sid}/analysis/release")
    def release(sid: Identifier, body: ReleaseClaim, request: Request):
        access.agent(request)
        return delivery.action(sid, body, "release")

    @router.post("/sessions/{sid}/analysis/commit")
    def commit(sid: Identifier, body: AnalysisResult, request: Request):
        access.agent(request)
        receipt = delivery.commit(sid, body)
        logger.info("commit sid=%s event_id=%s revision=%s", sid, receipt.event_id, receipt.session_revision)
        return receipt

    @router.get("/sessions/{sid}/stream")
    def stream(sid: Identifier, request: Request):
        browser = access.browser(request, sid)
        header = request.headers.get("last-event-id")
        return StreamingResponse(sse(workflow, changes, sid, header, browser.expires), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @router.post("/sessions/{sid}/reports", status_code=201)
    def report(sid: Identifier, body: ReportRequest, request: Request):
        access.agent(request)
        return delivery.report(sid, body)

    @router.get("/sessions/{sid}/reports/latest")
    def latest_report(sid: Identifier, request: Request, session_revision: Annotated[int | None, Query(ge=0, le=MAX_SAFE_INT)] = None):
        access.browser_or_agent(request, sid)
        with workflow.transaction() as repo:
            return stored_report(repo, sid, revision=session_revision)

    @router.get("/sessions/{sid}/reports/{report_id}/share")
    def report_share(sid: Identifier, report_id: Identifier, request: Request, format: Literal["markdown", "json"] = "markdown"):
        access.browser_or_agent(request, sid)
        with workflow.transaction() as repo:
            data = share_report(repo, sid, report_id, format)
        media, extension = ("application/json", "json") if format == "json" else ("text/markdown", "md")
        return Response(content=data, media_type=media,
                        headers={"Content-Disposition": f'attachment; filename="boardtrace-share.{extension}"'})

    @router.get("/capabilities")
    def capabilities(request: Request):
        access.agent(request)
        return Capabilities(**VERSION, serial_capture=workflow.settings.serial_enabled, firmware_project=workflow.settings.firmware_enabled)

    @router.get("/sessions/{sid}/serial-capture")
    @router.get("/sessions/{sid}/firmware-project")
    def future_capability(sid: Identifier, request: Request):
        access.browser_or_agent(request, sid)
        with workflow.transaction() as repo:
            repo.session(sid)
        raise Problem(501, "NOT_SUPPORTED", "The reserved serial and firmware adapters are disabled.")

    @router.post("/sessions/{sid}/pause")
    def pause(sid: Identifier, body: PauseRequest, request: Request):
        subject = access.browser_or_agent(request, sid, write=True)
        return workflow.pause(sid, subject, body)

    return router
