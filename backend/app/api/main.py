"""FastAPI application: REST commands and queries under /api/v1, health checks, WebSocket."""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi import Depends, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text

from app.adapters.bus.redis_streams import make_redis
from app.adapters.db.session import get_sessionmaker
from app.api import ws
from app.api.routes import auth, customer, forecast, ops, ops_dispatch, rider, sim, step6, store
from app.api.auth import Principal, current_principal
from app.api.schemas import ErrorResponse, HealthOut
from app.config import get_settings
from app.adapters.routing.service import RoutingUnavailable
from app.domain.errors import DomainError
from app.logging import configure_logging, get_logger
from app.services.context import build_context
from app.workers.base import Heartbeat

log = get_logger("api")
API = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging("api")
    s = get_settings()
    ctx = build_context("api", get_sessionmaker())
    app.state.ctx = ctx
    app.state.redis = make_redis(s.redis_url)
    # live replay: forward only the CURRENT run's events, so screens never mix two runs
    app.state.hub = ws.LiveHub(s.redis_url, run_id=(lambda: ctx.run_id) if s.sim_live else None)
    app.state.hub.start()

    def info():
        return {"routing": ctx.routing.snapshot(), **app.state.hub.info()}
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


app.add_middleware(GZipMiddleware, minimum_size=2048)  # the road layer is ~4.4 MB raw, ~0.6 MB gzipped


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


@app.middleware("http")
async def run_guard(request: Request, call_next):
    """Live replay: a command that names another run (X-Run-Id) is stale and rejected; while a reset is in
    progress no command is accepted. The Step 1/2 demo (SIM_LIVE=false) is unaffected."""
    s = get_settings()
    if s.sim_live and request.method == "POST" and request.url.path.startswith(API + "/") \
            and not request.url.path.startswith(API + "/auth/"):
        ctx = getattr(request.app.state, "ctx", None)
        try:
            st = ctx.clock.state if ctx is not None else None
        except (AttributeError, RuntimeError):
            st = None
        sent = request.headers.get("X-Run-Id")
        if st is not None and sent and sent != st.run_id:
            return _err(409, "STALE_RUN", "This command belongs to an earlier run and was not applied.",
                        {"current_run_id": st.run_id, "sent_run_id": sent})
        if st is not None and st.state == "resetting" and not request.url.path.endswith("/ops/sim/control"):
            return _err(409, "RUN_RESETTING", "The live replay is resetting. Try again in a moment.",
                        {"current_run_id": st.run_id})
    return await call_next(request)


def _err(status: int, code: str, message: str, details: dict | None = None, trace_id: str | None = None):
    return JSONResponse({"error": {"code": code, "message": message, "details": details or {}}},
                        status_code=status, headers={"X-Trace-Id": trace_id or ""})


@app.exception_handler(DomainError)
async def domain_error(request: Request, exc: DomainError):
    log.info("domain_error", code=exc.code, message=exc.message, path=request.url.path)
    return _err(exc.http_status, exc.code, exc.message, exc.details, getattr(request.state, "trace_id", None))


@app.exception_handler(RoutingUnavailable)
async def routing_unavailable(request: Request, exc: RoutingUnavailable):
    log.warning("routing_unavailable", path=request.url.path, error=str(exc))
    return _err(503, "ROUTING_UNAVAILABLE",
                "Travel times are unavailable right now, so nothing was reserved. Please try again in a moment.",
                None, getattr(request.state, "trace_id", None))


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


@app.get("/api/v1/map/roads", tags=["map"], responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}})
def road_layer(request: Request, principal: Principal = Depends(current_principal)):
    """Local road base layer (GeoJSON from the clipped OSM zone). Any signed-in role. (c) OpenStreetMap contributors."""
    s = get_settings()
    f = Path(s.data_dir) / "map" / "roads.geojson"
    if not f.exists():
        return _err(503, "MAP_NOT_BUILT", "The road layer is not built (python3 scripts/map.py build).")
    etag = '"' + json.loads((Path(s.map_dir) / "manifest.json").read_text())["roads"]["sha256"][:32] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return FileResponse(f, media_type="application/geo+json",
                        headers={"ETag": etag, "Cache-Control": "private, max-age=3600"})


for r in (auth.router, customer.router, store.router, rider.router, ops.router, ops_dispatch.router, sim.router,
          forecast.router, step6.router):
    app.include_router(r, prefix=API)
app.include_router(ws.router)
