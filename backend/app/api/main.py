"""FastAPI application: REST commands and queries under /api/v1, health checks, WebSocket."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.adapters.bus.redis_streams import make_redis
from app.adapters.db.session import get_sessionmaker
from app.api import ws
from app.api.routes import auth, customer, ops, rider, store
from app.api.schemas import HealthOut
from app.config import get_settings
from app.domain.errors import DomainError
from app.logging import configure_logging, get_logger
from app.services.context import build_context
from app.workers.base import Heartbeat

log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging("api")
    s = get_settings()
    ctx = build_context("api", get_sessionmaker())
    app.state.ctx = ctx
    app.state.redis = make_redis(s.redis_url)
    app.state.hub = ws.LiveHub(s.redis_url)
    app.state.hub.start()

    def info():
        return {"breaker": ctx.router.snapshot(), **app.state.hub.info()}
    hb = Heartbeat(ctx, "api", info).start()
    log.info("api_started", dev_controls=s.dev_controls)
    yield
    hb.stop()
    await app.state.hub.stop()


app = FastAPI(
    title="HyperSpeed API",
    version="1.0.0-step1",
    description="Quick-commerce simulation, Step 1. Synthetic data only. Demo login is NOT production authentication.",
    lifespan=lifespan,
)


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    trace_id = request.headers.get("X-Trace-Id") or uuid.uuid4().hex
    request.state.trace_id = trace_id
    structlog.contextvars.bind_contextvars(trace_id=trace_id)
    try:
        response = await call_next(request)
    finally:
        structlog.contextvars.unbind_contextvars("trace_id")
    response.headers["X-Trace-Id"] = trace_id
    return response


def _err(status: int, code: str, message: str, details: dict | None = None, trace_id: str | None = None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or {}}},
                        status_code=status, headers={"X-Trace-Id": trace_id or ""})


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    log.info("domain_error", code=exc.code, message=exc.message, path=request.url.path)
    return _err(exc.http_status, exc.code, exc.message, exc.details, getattr(request.state, "trace_id", None))


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict):
        return _err(exc.status_code, exc.detail.get("code", "ERROR"), exc.detail.get("message", ""),
                    exc.detail.get("details"), getattr(request.state, "trace_id", None))
    return _err(exc.status_code, "ERROR", str(exc.detail), None, getattr(request.state, "trace_id", None))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg")} for e in exc.errors()]
    return _err(422, "VALIDATION_FAILED", "Some fields are missing or invalid.", {"errors": errs},
                getattr(request.state, "trace_id", None))


@app.get("/health/live", response_model=HealthOut, tags=["health"])
def health_live():
    return {"status": "ok"}


@app.get("/health/ready", response_model=HealthOut, tags=["health"], responses={503: {"model": HealthOut}})
def health_ready(request: Request):
    checks = {}
    try:
        with request.app.state.ctx.session_factory() as s:
            s.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = f"error: {type(exc).__name__}"
    try:
        request.app.state.redis.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {type(exc).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)


API = "/api/v1"
for r in (auth.router, customer.router, store.router, rider.router, ops.router):
    app.include_router(r, prefix=API)
app.include_router(ws.router)
