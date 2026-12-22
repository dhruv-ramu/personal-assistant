"""FastAPI application factory."""

from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from della.api.deps import AppContext
from della.api.v1 import (
    ai,
    artifacts,
    auth,
    chat,
    conversations,
    devices,
    habits,
    health,
    integrations,
    memories,
    reminders,
    suggestions,
    sync,
    tasks,
)
from della.config import Settings, get_settings
from della.core.clock import Clock, SystemClock
from della.core.errors import AppError
from della.core.trace import accept_or_new, get_trace_id, set_trace_id
from della.db import make_engine, make_session_factory
from della.logs import configure_logging

log = logging.getLogger("della.api")


def _error(
    status: int,
    code: str,
    message: str,
    *,
    retryable: bool = False,
    details: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": message,
                "retryable": retryable,
                "details": details or {},
            },
            "meta": {"trace_id": get_trace_id()},
        },
        status_code=status,
        headers=headers,
    )


def create_app(settings: Settings | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings.database_url.get_secret_value())
    production = settings.env == "production"
    app = FastAPI(
        title="Della API",
        version="0.1.0",
        docs_url=None if production else "/docs",
        redoc_url=None,
        openapi_url=None if production else "/openapi.json",
    )
    app.state.ctx = AppContext(
        settings=settings, factory=make_session_factory(engine), clock=clock or SystemClock()
    )
    app.state.engine = engine

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "If-Match",
                "X-Request-ID",
                "Last-Event-ID",
                "X-Content-SHA256",
            ],
        )

    @app.middleware("http")
    async def trace_and_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        set_trace_id(accept_or_new(request.headers.get("x-request-id")))
        start = time.perf_counter()
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = get_trace_id()
        if request.url.path.startswith("/v1"):
            response.headers["Cache-Control"] = "no-store"
        route = request.scope.get("route")
        log.info(
            "request",
            extra={
                "method": request.method,
                "route": getattr(route, "path", "unmatched"),
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
            },
        )
        return response

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        headers = None
        if exc.status_code == 401:
            headers = {"WWW-Authenticate": "Bearer"}
        if exc.status_code == 429:
            headers = {"Retry-After": str(exc.details.get("retry_after_seconds", 60))}
        return _error(
            exc.status_code,
            exc.code,
            exc.message,
            retryable=exc.retryable,
            details=exc.details,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Echo locations and messages only, never the submitted values.
        issues = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", "")}
            for e in exc.errors()
        ]
        return _error(
            422, "validation_failed", "Request validation failed.", details={"issues": issues}
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=exc)
        return _error(
            500, "internal_error", "Something went wrong. Quote the trace ID.", retryable=True
        )

    for router in (
        health.router,
        auth.router,
        devices.router,
        tasks.router,
        conversations.router,
        chat.router,
        artifacts.router,
        ai.router,
        integrations.router,
        reminders.router,
        memories.router,
        sync.router,
        suggestions.router,
        habits.router,
    ):
        app.include_router(router)
    return app


def app_factory() -> FastAPI:
    """Entry point for `uvicorn --factory della.app:app_factory`."""
    return create_app()
