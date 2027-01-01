import asyncio
from contextlib import asynccontextmanager, suppress
from importlib.metadata import version
from pathlib import Path
import sqlite3
from time import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from ..config import Settings
from ..domain.constraints import Problem
from ..persistence.database import Database, exclusive_service
from ..schemas.api import ErrorDetail
from ..schemas.common import Identifier
from ..workflow.delivery import Delivery
from ..workflow.sessions import Workflow
from .events import Changes
from .routes import router_for
from .security import Access, LocalGateway, error_response, logger, version_problem


def create_app(settings: Settings, *, clock=time) -> FastAPI:
    database = Database(settings.database)
    workflow = Workflow(database, settings, clock)
    delivery = Delivery(workflow)
    access = Access(workflow)
    changes = Changes()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        lock = settings.database.with_suffix(settings.database.suffix + ".service-lock")
        with exclusive_service(lock):
            await run_in_threadpool(database.migrate)
            await run_in_threadpool(delivery.reconcile, startup=True)
            loop = asyncio.get_running_loop()
            database.on_change = lambda: loop.call_soon_threadsafe(changes.notify)

            async def expire():
                while True:
                    await asyncio.sleep(1)
                    try:
                        await run_in_threadpool(delivery.reconcile)
                    except sqlite3.OperationalError:
                        logger.warning("lease sweep could not access SQLite")

            task = asyncio.create_task(expire())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                database.on_change = None

    app = FastAPI(title="BoardTrace", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan, redirect_slashes=False)
    app.add_middleware(LocalGateway, settings=settings)
    app.include_router(router_for(workflow, delivery, access, changes, version("boardtrace")))

    @app.exception_handler(Problem)
    async def handle_problem(request: Request, exc: Problem):
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_model(request: Request, exc: RequestValidationError):
        if any(item["loc"][-1:] == ("schema_version",) and item["type"] == "literal_error" for item in exc.errors()):
            return error_response(version_problem())
        details = [
            ErrorDetail(field=".".join(str(key) for key in item["loc"])[:240], reason=item["type"])
            for item in exc.errors()[:20]
        ]
        return error_response(Problem(422, "INVALID_REQUEST", "Request failed contract validation", details=details))

    @app.exception_handler(HTTPException)
    async def handle_http(request: Request, exc: HTTPException):
        code = "NOT_FOUND" if exc.status_code == 404 else "INVALID_REQUEST"
        return error_response(Problem(exc.status_code, code, "HTTP request could not be processed"))

    @app.exception_handler(sqlite3.Error)
    async def handle_sqlite(request: Request, exc: sqlite3.Error):
        if (getattr(exc, "sqlite_errorcode", 0) & 0xff) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            return error_response(Problem(503, "SERVICE_UNAVAILABLE", "Local storage is temporarily busy", retryable=True))
        logger.error("storage operation failed type=%s", type(exc).__name__)
        return error_response(Problem(500, "INTERNAL_ERROR", "Local storage operation failed"))

    @app.exception_handler(UnicodeError)
    async def handle_unicode(request: Request, exc: UnicodeError):
        return error_response(Problem(422, "INVALID_REQUEST", "Request text must be valid UTF-8"))

    dist = settings.dist.resolve() if settings.dist else None
    assets = dist / "assets" if dist else None
    if assets and assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets, follow_symlink=False), name="assets")

    def index_page():
        index: Path | None = dist / "index.html" if dist else None
        if index and index.is_file() and index.resolve().is_relative_to(dist):
            return FileResponse(index)
        return HTMLResponse(
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>BoardTrace</title>'
            '<main><h1>BoardTrace 本地服务</h1><p>服务已启动。Vue 工作台构建产物尚未配置。</p></main></html>'
        )

    @app.get("/")
    def index():
        return index_page()

    @app.get("/workspace/{sid}")
    def workspace_page(sid: Identifier):
        return index_page()

    return app
