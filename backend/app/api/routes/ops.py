"""Operations routes: sees everything. Development controls only when DEV_CONTROLS=true."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.clock import wall_now
from app.adapters.db.models import Alert, DevControl, Order, ProcessHeartbeat
from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import (CancelIn, ErrorResponse, OkOut, OpsHealth, OpsMap, OpsOverview, OrderOut,
                             RoadMapOut, RoutingFaultIn, TravelConditionIn, ExplanationOut)
from app.domain import events as E
from app.domain.errors import NotFound
from app.services import cancellation, map_views, queries
from app.services.common import audit
from app.services.travel import current_condition, set_condition

router = APIRouter(prefix="/ops", tags=["ops"])
ops = require("ops")
ERR = {403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}


@router.get("/overview", response_model=OpsOverview)
def overview(_: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return queries.ops_overview(session, ctx)


@router.get("/map", response_model=OpsMap)
def map_view(_: Principal = Depends(ops), session: Session = Depends(get_session)):
    return queries.ops_map(session)


@router.get("/road-map", response_model=RoadMapOut)
def road_map(_: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Everything: stores, riders' saved / last-known points, active customer points and planned routes."""
    return map_views.ops_road_map(session, ctx)


@router.get("/orders/{order_id}", response_model=OrderOut, responses=ERR)
def order(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    try:
        o = session.get(Order, uuid.UUID(order_id))
    except ValueError:
        o = None
    if o is None:
        raise NotFound("Order not found.")
    return queries.orders_out(session, [o], ctx.clock.now())[0]


@router.get("/orders/{order_id}/explanation", response_model=ExplanationOut, responses=ERR)
def order_explanation(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session)):
    """Why this decision? Selected store, rider and trip, predicted times, per-order delay, score parts, Safety Guard
    result, main rejected choices, matching method / fallback and policy version (Step 4 smart dispatch)."""
    try:
        oid = uuid.UUID(order_id)
    except ValueError:
        raise NotFound("Order not found.")
    e = queries.explanation(session, oid)
    if e is None:
        raise NotFound("No explanation recorded for this order (baseline dispatch, or not offered yet).")
    return e


@router.get("/health", response_model=OpsHealth)
def health(request: Request, _: Principal = Depends(ops), session: Session = Depends(get_session),
           ctx=Depends(get_ctx)):
    now = ctx.clock.now()
    wall = wall_now()  # heartbeat ages are real seconds, also under the live replay run clock
    stale = ctx.settings.heartbeat_stale_seconds
    procs = []
    breakers = []
    for hb in session.execute(select(ProcessHeartbeat).order_by(ProcessHeartbeat.name, ProcessHeartbeat.started_at.desc())).scalars():
        age = (wall - hb.last_beat_at).total_seconds()
        if age > 600:
            continue  # long-gone processes
        procs.append({"process_id": hb.process_id, "name": hb.name, "pid": hb.pid, "started_at": hb.started_at.isoformat(),
                      "last_beat_at": hb.last_beat_at.isoformat(), "age_s": round(age, 1), "healthy": age <= stale,
                      "info": hb.info or {}})
        rt = (hb.info or {}).get("routing")
        if rt and age <= stale:
            for inst, d in rt.get("instances", {}).items():
                b = d.get("breaker", {})
                breakers.append({"process": hb.process_id, "instance": inst, "state": b.get("state", "?"),
                                 "calls_in_window": b.get("calls_in_window", 0),
                                 "failures_in_window": b.get("failures_in_window", 0),
                                 "failure_rate": b.get("failure_rate", 0.0),
                                 "latency_p50_ms": d.get("latency_ms", {}).get("p50"),
                                 "latency_p95_ms": d.get("latency_ms", {}).get("p95"),
                                 "sources": d.get("sources", {}), "last_error": d.get("last_error")})
    r = request.app.state.redis
    redis_ok, streams, dlq = True, [], []
    try:
        for name in E.ALL_STREAMS:
            length = r.xlen(name)
            groups = []
            if length or r.exists(name):
                for g in r.xinfo_groups(name):
                    groups.append({"name": _s(g["name"]), "pending": int(g["pending"]),
                                   "lag": int(g["lag"]) if g.get("lag") is not None else None,
                                   "consumers": int(g["consumers"])})
            streams.append({"stream": name, "length": int(length), "groups": groups})
            dlq.append({"stream": E.dlq(name), "length": int(r.xlen(E.dlq(name))), "groups": []})
    except Exception:
        redis_ok = False
    c = queries.counts_for_health(session)
    fault = session.get(DevControl, "routing_fault")
    state = current_condition(session)
    snap = ctx.routing.snapshot()
    manifest_ts = None
    try:
        import json
        from pathlib import Path
        manifest_ts = json.loads((Path(ctx.settings.map_dir) / "manifest.json").read_text())["clipped"].get(
            "source_osm_timestamp")
    except Exception:
        pass
    return {
        "generated_at": now.isoformat(), "db_ok": True, "redis_ok": redis_ok, "processes": procs,
        "streams": streams, "dlq": dlq, "dead_letters": c["dead_letters"], "outbox_unpublished": c["outbox_unpublished"],
        "breakers": breakers, "alerts": queries.open_alerts(session),
        "routing": {"mode": snap["mode"], "condition": state.condition, "condition_version": state.version,
                    "closure_version": state.closure_version, "condition_label": "routing preview",
                    "data_versions": {k: v["data_version"] for k, v in snap["instances"].items()},
                    "matrix_versions": snap["matrix"], "map_source_osm_timestamp": manifest_ts},
        "dev_controls": {"enabled": ctx.settings.dev_controls, "routing_fault": fault.value if fault else "none",
                         "travel_condition": state.condition},
    }


def _s(v):
    return v.decode() if isinstance(v, bytes) else v


@router.post("/orders/{order_id}/cancel", response_model=OrderOut, responses=ERR)
def cancel(order_id: str, request: Request, body: CancelIn | None = None, p: Principal = Depends(ops),
           key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    reason = (body.reason if body else None) or "ops_cancel"

    def fn(s, c):
        try:
            oid = uuid.UUID(order_id)
        except ValueError:
            raise NotFound("Order not found.")
        o = cancellation.cancel_order(s, c, oid, actor=p.key, reason=reason)
        s.flush()
        return queries.orders_out(s, [o], c.clock.now())[0]
    return run_command(request, ctx, p, key, {"order_id": order_id, "reason": reason}, fn)


@router.post("/alerts/{alert_id}/resolve", response_model=OkOut, responses=ERR)
def resolve_alert(alert_id: int, request: Request, p: Principal = Depends(ops), key: str = Depends(idempotency_key),
                  ctx=Depends(get_ctx)):
    def fn(s, c):
        a = s.get(Alert, alert_id, with_for_update=True)
        if a is None:
            raise NotFound("Alert not found.")
        if a.resolved_at is None:
            a.resolved_at = c.clock.now()
        return {"ok": True}
    return run_command(request, ctx, p, key, {"alert_id": alert_id}, fn)


@router.post("/dev/travel-condition", response_model=OkOut, responses=ERR)
def travel_condition(body: TravelConditionIn, request: Request, p: Principal = Depends(ops),
                     key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    """Development only: ROUTING PREVIEW of travel conditions (DRY / LIGHT / HEAVY). Not complete Rain Mode.
    Saved for all processes and published on world.events; ETAs and active trips are then re-planned."""
    if not ctx.settings.dev_controls:
        raise HTTPException(403, detail={"code": "DEV_CONTROLS_DISABLED",
                                         "message": "Development controls are disabled (set DEV_CONTROLS=true in .env)."})

    def fn(s, c):
        st = set_condition(s, c, body.condition, p.key)
        audit(s, c, p.key, "dev.travel_condition", "travel_condition", "1", {"condition": st.condition,
                                                                             "version": st.version})
        return {"ok": True}
    return run_command(request, ctx, p, key, body.model_dump(), fn)


@router.post("/dev/routing-fault", response_model=OkOut, responses=ERR)
def routing_fault(body: RoutingFaultIn, request: Request, p: Principal = Depends(ops),
                  key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    """Development only: force routing to fail or respond slowly in every process that makes routing calls."""
    if not ctx.settings.dev_controls:
        raise HTTPException(403, detail={"code": "DEV_CONTROLS_DISABLED",
                                         "message": "Development controls are disabled (set DEV_CONTROLS=true in .env)."})

    def fn(s, c):
        s.execute(insert(DevControl).values(key="routing_fault", value=body.mode, updated_at=c.clock.now())
                  .on_conflict_do_update(index_elements=["key"], set_={"value": body.mode, "updated_at": c.clock.now()}))
        audit(s, c, p.key, "dev.routing_fault", "dev_control", "routing_fault", {"mode": body.mode})
        c.faults.set_routing_mode(body.mode)  # this process at once; others within ~1 s
        return {"ok": True}
    return run_command(request, ctx, p, key, body.model_dump(), fn)
