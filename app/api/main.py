"""FastAPI application: thin HTTP adapter over the shared service layer."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__
from app.api import routes
from app.core.config import Settings
from app.core.container import Container
from app.core.errors import PayloadTooLargeError, StudioError
from app.core.logging import configure_logging, request_id_var
from app.mcp.server import build_mcp, wrap_auth

log = logging.getLogger("studio.api")


class BodyLimitMiddleware:
    """Reject oversized bodies early (Content-Length) and while streaming."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        cl = headers.get(b"content-length")
        if cl and cl.isdigit() and int(cl) > self.limit:
            await self._reject(scope, receive, send)
            return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.limit:
                    raise PayloadTooLargeError("request body is too large")
            return msg

        await self.app(scope, limited, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        err = PayloadTooLargeError(f"request body exceeds {self.limit // (1024 * 1024)} MB")
        resp = JSONResponse(err.to_dict(), status_code=413)
        await resp(scope, receive, send)


def create_app(container: Container | None = None, settings: Settings | None = None) -> FastAPI:
    box = container or Container(settings)
    configure_logging(box.settings.log_level)
    mcp = build_mcp(box)
    mcp_app = wrap_auth(mcp.streamable_http_app(), box)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from app.automation.scheduler import Scheduler
        from app.automation.watcher import Watcher

        await box.start()
        tasks: list[asyncio.Task[None]] = []
        if box.settings.scheduler_enabled:
            tasks.append(asyncio.create_task(Scheduler(box).run()))
        if box.settings.watch_dir:
            tasks.append(asyncio.create_task(Watcher(box, box.settings.watch_dir).run()))
        async with mcp.session_manager.run():
            try:
                yield
            finally:
                for t in tasks:
                    t.cancel()
                for t in tasks:
                    with contextlib.suppress(asyncio.CancelledError):
                        await t
                await box.stop()

    app = FastAPI(
        title="Image Studio",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if box.settings.docs_enabled else None,
        openapi_url="/openapi.json" if box.settings.docs_enabled else None,
        redoc_url=None,
    )
    app.state.box = box
    app.add_middleware(BodyLimitMiddleware, limit=box.settings.max_upload_bytes + 1024 * 1024)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Any:
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:12]
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(StudioError)
    async def studio_error(_: Request, exc: StudioError) -> JSONResponse:
        headers = {}
        if hasattr(exc, "retry_after"):
            headers["Retry-After"] = str(exc.retry_after)
        return JSONResponse(exc.to_dict(), status_code=exc.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def request_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0]
        loc = [str(p) for p in first["loc"] if p != "body"]
        body = {
            "code": "validation_error",
            "message": str(first["msg"]),
            "field": ".".join(loc[1:] or loc) or None,
        }
        return JSONResponse(body, status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse(
            {"code": "internal_error", "message": "internal server error", "field": None},
            status_code=500,
        )

    ui_dir = box.settings.ui_dir
    if (ui_dir / "index.html").is_file():
        app.mount("/ui", StaticFiles(directory=ui_dir, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        async def home() -> RedirectResponse:
            return RedirectResponse("ui/")  # relative, so it works behind a path prefix

    app.include_router(routes.public)
    app.include_router(routes.v1, prefix="/v1")
    app.mount("/", mcp_app)  # serves /mcp; mounted last so API routes win
    return app
