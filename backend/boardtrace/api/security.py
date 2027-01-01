from dataclasses import dataclass
from hashlib import sha256
import hmac
import secrets
from time import perf_counter
from urllib.parse import parse_qs
import logging

from fastapi import Request, Response
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from ..config import Settings
from ..domain.constraints import VERSION, Problem, new_id, not_found, utc
from ..schemas.api import ErrorDetail
from ..schemas.common import SCHEMA_VERSION
from ..schemas.local import BrowserContext, BrowserExchange, BrowserTicket
from ..workflow.sessions import Workflow

VERSION_HEADER = "x-boardtrace-schema-version"
COOKIE = "boardtrace_session"
logger = logging.getLogger("uvicorn.error")


def version_problem() -> Problem:
    return Problem(409, "VERSION_MISMATCH", "Unsupported wire version",
                   details=[ErrorDetail(field="schema_version", reason=f"Supported version: {SCHEMA_VERSION}")])


def error_response(problem: Problem) -> JSONResponse:
    return JSONResponse(problem.error.model_dump(mode="json"), status_code=problem.status,
                        headers={VERSION_HEADER: SCHEMA_VERSION, "Cache-Control": "no-store",
                                 "X-Content-Type-Options": "nosniff"})


class LocalGateway:
    """Reject external hosts and origins before parsing bounded request bodies."""

    def __init__(self, app, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path, method = scope["path"], scope["method"]
        api = path == "/api/v1" or path.startswith("/api/v1/")
        try:
            if headers.getlist("host") != [self.settings.host]:
                raise Problem(403, "FORBIDDEN", "Use the configured loopback host")
            if headers.getlist("origin") not in ([], [self.settings.origin]):
                raise Problem(403, "FORBIDDEN", "Origin is outside this workspace")
            if api:
                version = headers.getlist(VERSION_HEADER)
                if method == "GET" and path.endswith("/stream"):
                    version = parse_qs(scope["query_string"].decode("ascii", errors="replace")).get("schema_version", [])
                if version != [SCHEMA_VERSION]:
                    raise version_problem()
            if method in {"POST", "PATCH", "PUT", "DELETE"}:
                media = headers.get("content-type", "").partition(";")[0].strip().lower()
                multipart = method == "POST" and path.endswith("/attachments")
                limit = self.settings.upload_limit + 16 * 1024 if multipart else self.settings.json_limit
                length = headers.get("content-length")
                if length is not None:
                    if not length.isdecimal():
                        raise Problem(400, "INVALID_REQUEST", "Invalid content length")
                    if len(length) > 10 or int(length) > limit:
                        raise Problem(413, "PAYLOAD_TOO_LARGE", "Request body exceeds the local limit")
                body = bytearray()
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > limit:
                        raise Problem(413, "PAYLOAD_TOO_LARGE", "Request body exceeds the local limit")
                    if not message.get("more_body", False):
                        break
                if body and media != ("multipart/form-data" if multipart else "application/json"):
                    raise Problem(415, "UNSUPPORTED_MEDIA_TYPE", "Use the content type declared by this route")
                original_receive = receive
                delivered = False

                async def buffered():
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await original_receive()

                receive = buffered
        except Problem as problem:
            await error_response(problem)(scope, receive, send)
            return
        started = perf_counter()
        status = None

        async def response_headers(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                response = MutableHeaders(scope=message)
                response["Cache-Control"] = "no-store"
                response["X-Content-Type-Options"] = "nosniff"
                response["Referrer-Policy"] = "no-referrer"
                response["Cross-Origin-Resource-Policy"] = "same-origin"
                response["Content-Security-Policy"] = (
                    "default-src 'self'; img-src 'self' data:; object-src 'none'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                )
                if api:
                    response[VERSION_HEADER] = SCHEMA_VERSION
            await send(message)

        try:
            await self.app(scope, receive, response_headers)
        except Exception as exc:
            if not api or status is not None:
                raise
            logger.error("unhandled API failure type=%s", type(exc).__name__)
            await error_response(Problem(500, "INTERNAL_ERROR", "Local service operation failed"))(
                scope, receive, response_headers,
            )
        finally:
            if api:
                route = getattr(scope.get("route"), "path", "unmatched")
                logger.info("%s %s status=%s elapsed_ms=%.1f", method, route,
                            status if status is not None else "disconnected", 1000 * (perf_counter() - started))


def token_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Browser:
    subject: str
    expires: float
    csrf: str


class Access:
    def __init__(self, workflow: Workflow):
        self.workflow = workflow
        self.settings = workflow.settings
        self.agent_digest = token_digest(self.settings.agent_token)

    def agent(self, request: Request) -> str:
        header = request.headers.get("authorization", "")
        prefix, _, provided = header.partition(" ")
        if prefix.lower() != "bearer" or not hmac.compare_digest(self.agent_digest, token_digest(provided)):
            raise Problem(401, "UNAUTHENTICATED", "Agent credential required")
        return "agent"

    def browser(self, request: Request, sid: str, *, write: bool = False) -> Browser:
        cookie = request.cookies.get(COOKIE)
        if not cookie:
            raise Problem(401, "UNAUTHENTICATED", "Browser session required")
        with self.workflow.transaction() as repo:
            row = repo.db.execute(
                "SELECT * FROM browser_access WHERE session_id=? AND cookie_digest=? AND expires>?",
                (sid, token_digest(cookie), repo.now),
            ).fetchone()
        if row is None:
            raise not_found()
        if write and (request.headers.get("origin") != self.settings.origin or not hmac.compare_digest(
            row["csrf"].encode(), request.headers.get("x-boardtrace-csrf", "").encode(),
        )):
            raise Problem(403, "FORBIDDEN", "Browser write requires matching Origin and CSRF token")
        return Browser(row["access_id"], row["expires"], row["csrf"])

    def browser_or_agent(self, request: Request, sid: str, *, write: bool = False) -> str:
        if "authorization" in request.headers:
            return self.agent(request)
        return self.browser(request, sid, write=write).subject

    def ticket(self, sid: str) -> BrowserTicket:
        with self.workflow.transaction(write=True) as repo:
            repo.session(sid)
            result = secrets.token_urlsafe(32)
            expires = repo.now + self.settings.browser_ticket_sec
            repo.db.execute(
                "DELETE FROM browser_access WHERE (cookie_digest IS NULL AND ticket_expires<=?) OR expires<=?",
                (repo.now, repo.now),
            )
            repo.db.execute(
                "INSERT INTO browser_access(access_id,session_id,ticket_digest,ticket_expires) VALUES (?,?,?,?)",
                (new_id(), sid, token_digest(result), expires),
            )
            return BrowserTicket(**VERSION, session_id=sid, ticket=result, expires_at=utc(expires))

    def exchange(self, body: BrowserExchange, request: Request, response: Response) -> BrowserContext:
        if request.headers.get("origin") != self.settings.origin:
            raise Problem(403, "FORBIDDEN", "Browser exchange requires the workspace Origin")
        with self.workflow.transaction(write=True) as repo:
            row = repo.db.execute(
                "SELECT * FROM browser_access WHERE ticket_digest=? AND ticket_expires>? AND cookie_digest IS NULL",
                (token_digest(body.ticket), repo.now),
            ).fetchone()
            if row is None:
                raise Problem(401, "UNAUTHENTICATED", "Browser ticket is invalid, expired or used")
            cookie, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            expires = repo.now + self.settings.browser_session_sec
            repo.db.execute("UPDATE browser_access SET cookie_digest=?,csrf=?,expires=? WHERE access_id=?",
                            (token_digest(cookie), csrf, expires, row["access_id"]))
            sid = row["session_id"]
        response.set_cookie(COOKIE, cookie, max_age=int(self.settings.browser_session_sec), httponly=True,
                            samesite="strict", path=f"/api/v1/sessions/{sid}")
        return BrowserContext(**VERSION, session_id=sid, csrf_token=csrf, expires_at=utc(expires))
