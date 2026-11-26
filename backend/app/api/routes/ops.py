"""Operations routes: sees everything. Development controls only when DEV_CONTROLS=true."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.db.models import Alert, DevControl, Order, ProcessHeartbeat
from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import CancelIn, ErrorResponse, OkOut, OpsHealth, OpsMap, OpsOverview, OrderOut, RoutingFaultIn
from app.domain import events as E
from app.domain.errors import NotFound
from app.services import cancellation, queries
from app.services.common import audit

router = APIRouter(prefix="/ops", tags=["ops"])
ops = require("ops")
ERR = {403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}


@router.get("/overview", response_model=OpsOverview)
def overview(_: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return queries.ops_overview(session, ctx)


@router.get("/map", response_model=OpsMap)
def map_view(_: Principal = Depends(ops), session: Session = Depends(get_session)):
    return queries.ops_map(session)


@router.get("/orders/{order_id}", response_model=OrderOut, responses=ERR)
def order(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    try:
        o = session.get(Order, uuid.UUID(order_id))
    except ValueError:
        o = None
    if o is None:
        raise NotFound("Order not found.")
    return queries.orders_out(session, [o], ctx.clock.now())[0]


@router.get("/health", response_model=OpsHealth)
def health(request: Request, _: Principal = Depends(ops), session: Session = Depends(get_session),
           ctx=Depends(get_ctx)):
    now = ctx.clock.now()
    stale = ctx.settings.heartbeat_stale_seconds
    procs = []
    breakers = []
    for hb in session.execute(select(ProcessHeartbeat).order_by(ProcessHeartbeat.name, ProcessHeartbeat.started_at.desc())).scalars():
        age = (now - hb.last_beat_at).total_seconds()
        if age > 600:
            continue  # long-gone processes
        procs.append({"process_id": hb.process_id, "name": hb.name, "pid": hb.pid, "started_at": hb.started_at.isoformat(),
                      "last_beat_at": hb.last_beat_at.isoformat(), "age_s": round(age, 1), "healthy": age <= stale,
                      "info": hb.info or {}})
        b = (hb.info or {}).get("breaker")
        if b and age <= stale:
            breakers.append({"process": hb.process_id, "state": b.get("state", "?"),
                             "calls_in_window": b.get("calls_in_window", 0), "failures_in_window": b.get("failures_in_window", 0),
                             "failure_rate": b.get("failure_rate", 0.0), "fallbacks": b.get("fallbacks", 0),
                             "unavailable": b.get("unavailable", 0)})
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
    return {
        "generated_at": now.isoformat(), "db_ok": True, "redis_ok": redis_ok, "processes": procs,
        "streams": streams, "dlq": dlq, "dead_letters": c["dead_letters"], "outbox_unpublished": c["outbox_unpublished"],
        "breakers": breakers, "alerts": queries.open_alerts(session),
        "dev_controls": {"enabled": ctx.settings.dev_controls, "routing_fault": fault.value if fault else "none"},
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
