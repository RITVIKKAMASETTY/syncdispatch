"""Live replay (Step 3): the shared run clock, ops controls, manual switches, simulated rider positions and
restocks from the scenario tape. Everything here is enabled only when SIM_LIVE=true (the separate live-replay
stack started by `scripts/sim.py live`); the Step 1/2 demo answers enabled=false / 403.
"""
from __future__ import annotations

from datetime import timedelta

import orjson
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.clock import ClockState, control, wall_now
from app.adapters.db.ledgers import SqlStockLedger
from app.adapters.db.models import AuditLog, DevControl, Inventory, Order, Rider, SafetyViolation, Store
from app.api.auth import Principal, current_principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import (ErrorResponse, OkOut, SimClockOut, SimControlIn, SimManualIn, SimPositionsOut,
                             SimRestockIn, SimStatusOut)
from app.domain import events as E
from app.domain.errors import Conflict, NotFound
from app.domain.states import OPEN_ORDER_STATUSES
from app.services.common import audit

router = APIRouter(tags=["live replay"])
ops = require("ops")
ERR = {403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}
MANUAL_PREFIX = "sim.manual."


def positions_key(run_id: str) -> str:
    return f"sim:pos:{run_id}"


def driver_key(run_id: str) -> str:
    return f"sim:driver:{run_id}"


def _state(ctx) -> ClockState | None:
    if not ctx.settings.sim_live:
        return None
    try:
        return ctx.clock.state
    except (AttributeError, RuntimeError):
        return None


def _require_live(ctx) -> ClockState:
    st = _state(ctx)
    if st is None:
        raise HTTPException(403, detail={"code": "LIVE_REPLAY_DISABLED",
                                         "message": "Live replay is not running here (start it with scripts/sim.py live)."})
    return st


def clock_out(ctx) -> dict:
    st = _state(ctx)
    if st is None:
        return {"enabled": False}
    w = wall_now()
    return {"enabled": True, "run_id": st.run_id, "state": st.state, "speed": st.speed,
            "sim_now": st.sim_at(w).isoformat(), "wall_now": w.isoformat(), "scenario": st.scenario, "seed": st.seed}


@router.get("/sim/clock", response_model=SimClockOut)
def sim_clock(_: Principal = Depends(current_principal), ctx=Depends(get_ctx)):
    """Any signed-in role: the shared simulated clock, so every screen shows the same (simulated) time."""
    return clock_out(ctx)


def manual_actors(session: Session) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"rider": [], "store": []}
    for k in session.execute(select(DevControl.key).where(DevControl.key.like(f"{MANUAL_PREFIX}%"),
                                                          DevControl.value == "1")).scalars():
        _, _, kind, ident = k.split(".", 3)
        out.setdefault(kind, []).append(ident)
    return {k: sorted(v) for k, v in out.items()}


def sim_kpis(session: Session, ctx, run_id: str) -> dict:
    """KPIs of THIS run only (records carry run_id). The benchmark report is the reference for numbers."""
    now = ctx.clock.now()
    window = ctx.settings.sim_service_window_s
    by_status = dict(session.execute(select(Order.status, func.count()).where(Order.run_id == run_id)
                                     .group_by(Order.status)).all())
    dur = func.extract("epoch", Order.delivered_at - Order.created_at)
    n_del, avg_s, on_time, late = session.execute(select(
        func.count(), func.avg(dur), func.count().filter(dur <= window), func.count().filter(dur > window),
    ).where(Order.run_id == run_id, Order.status == "DELIVERED")).one()
    open_late = session.execute(select(func.count()).where(
        Order.run_id == run_id, Order.status.in_([s.value for s in OPEN_ORDER_STATUSES]),
        Order.created_at < now - timedelta(seconds=window))).scalar() or 0
    code = AuditLog.detail["code"].astext
    key = AuditLog.detail["idempotency_key"].astext
    refused = dict(session.execute(select(code, func.count(func.distinct(key))).where(
        AuditLog.run_id == run_id, AuditLog.action == "order.refused").group_by(code)).all())
    orders = sum(by_status.values())
    attempts = orders + sum(refused.values())
    riders = dict(session.execute(select(Rider.status, func.count()).group_by(Rider.status)).all())
    violations = session.execute(select(func.count()).select_from(SafetyViolation)
                                 .where(SafetyViolation.run_id == run_id)).scalar() or 0
    return {
        "attempts": attempts, "confirmed": orders, "delivered": int(n_del or 0),
        "active": sum(v for k, v in by_status.items() if k in [s.value for s in OPEN_ORDER_STATUSES]),
        "refused_stock": int(refused.get("NO_SINGLE_STORE", 0)), "refused_capacity": int(refused.get("REFUSED_CAPACITY", 0)),
        "cancelled": int(by_status.get("CANCELLED", 0)), "service_window_s": window, "on_time": int(on_time or 0),
        "on_time_share": (int(on_time or 0) / attempts) if attempts else None,  # over ALL attempts, as in the benchmark
        "window_breaches": int(late or 0) + int(open_late), "avg_delivery_s": float(avg_s) if avg_s is not None else None,
        "riders_by_status": {k: int(v) for k, v in riders.items()}, "safety_violations": int(violations),
    }


def _redis_hash(request: Request, key: str) -> dict[str, bytes]:
    try:
        return request.app.state.redis.hgetall(key) or {}
    except Exception:
        return {}


@router.get("/ops/sim/status", response_model=SimStatusOut, responses=ERR)
def sim_status(request: Request, _: Principal = Depends(ops), session: Session = Depends(get_session),
               ctx=Depends(get_ctx)):
    st = _state(ctx)
    if st is None:
        return {"clock": {"enabled": False}, "tape": {}, "driver": {}, "kpis": None, "manual": {"rider": [], "store": []},
                "stores": []}
    drv = {k.decode() if isinstance(k, bytes) else k: (v.decode() if isinstance(v, bytes) else v)
           for k, v in _redis_hash(request, driver_key(st.run_id)).items()}
    for k in list(drv):
        try:
            drv[k] = orjson.loads(drv[k])
        except Exception:
            pass
    return {"clock": clock_out(ctx), "tape": st.info or {}, "driver": drv, "kpis": sim_kpis(session, ctx, st.run_id),
            "manual": manual_actors(session),
            "stores": list(session.execute(select(Store.id).order_by(Store.id)).scalars())}


@router.post("/ops/sim/control", response_model=SimClockOut, responses=ERR)
def sim_control(body: SimControlIn, request: Request, p: Principal = Depends(ops), key: str = Depends(idempotency_key),
                ctx=Depends(get_ctx)):
    """Pause / resume / speed (1x, 10x, 60x) for EVERY process at once, or request a reset. A reset destroys ONLY
    this live replay's own database and Redis data, then starts a fresh run with a new run id (type 'reset')."""
    _require_live(ctx)
    if body.action == "speed" and body.speed is None:
        raise HTTPException(422, detail={"code": "SPEED_REQUIRED", "message": "Choose 1, 10 or 60."})
    if body.action == "reset" and (body.confirm or "").strip().lower() != "reset":
        raise HTTPException(409, detail={"code": "RESET_NOT_CONFIRMED",
                                         "message": "Type 'reset' to confirm. Only the live-replay data is destroyed."})

    def fn(s, c):
        action = "reset_requested" if body.action == "reset" else body.action
        from app.adapters.clock import StaleRun
        try:
            new = control(s, action, speed=float(body.speed) if body.speed else None, run_id=body.run_id)
        except StaleRun as e:
            raise Conflict("That control was for an earlier run.", code="STALE_RUN", details={"current_run_id": e.current})
        audit(s, c, p.key, f"sim.{body.action}", "run_clock", new.run_id,
              {"speed": new.speed, "state": new.state, "version": new.version})
        w = wall_now()
        return {"enabled": True, "run_id": new.run_id, "state": new.state, "speed": new.speed,
                "sim_now": new.sim_at(w).isoformat(), "wall_now": w.isoformat(), "scenario": new.scenario,
                "seed": new.seed}
    res = run_command(request, ctx, p, key, body.model_dump(), fn)
    if hasattr(ctx.clock, "refresh"):
        ctx.clock.refresh()  # this process at once; the others within their refresh interval
    return res


@router.post("/ops/sim/manual", response_model=OkOut, responses=ERR)
def sim_manual(body: SimManualIn, request: Request, p: Principal = Depends(ops), key: str = Depends(idempotency_key),
               ctx=Depends(get_ctx)):
    """Manual switch: the simulated actor for this store or rider stops acting; a person uses its screen instead."""
    _require_live(ctx)

    def fn(s, c):
        model = Rider if body.kind == "rider" else Store
        if s.get(model, body.id) is None:
            raise NotFound(f"Unknown {body.kind}.")
        k = f"{MANUAL_PREFIX}{body.kind}.{body.id}"
        now = c.clock.now()
        v = "1" if body.manual else "0"
        s.execute(insert(DevControl).values(key=k, value=v, updated_at=now)
                  .on_conflict_do_update(index_elements=["key"], set_={"value": v, "updated_at": now}))
        audit(s, c, p.key, "sim.manual", body.kind, body.id, {"manual": body.manual})
        return {"ok": True}
    return run_command(request, ctx, p, key, body.model_dump(), fn)


@router.get("/ops/sim/positions", response_model=SimPositionsOut, responses=ERR)
def sim_positions(request: Request, _: Principal = Depends(ops), ctx=Depends(get_ctx)):
    """Simulated rider positions along their planned road routes (throttled). Labelled: simulated, not GPS."""
    st = _state(ctx)
    if st is None:
        return {"run_id": None, "positions": []}
    out = []
    for _, raw in sorted(_redis_hash(request, positions_key(st.run_id)).items()):
        try:
            d = orjson.loads(raw)
        except Exception:
            continue
        if d.get("run_id") == st.run_id:
            out.append({k: d.get(k) for k in ("rider_id", "lat", "lng", "status", "leg", "order_id", "sim_at")})
    return {"run_id": st.run_id, "positions": out}


@router.post("/ops/sim/restock", response_model=OkOut, responses=ERR)
def sim_restock(body: SimRestockIn, request: Request, p: Principal = Depends(ops), key: str = Depends(idempotency_key),
                ctx=Depends(get_ctx)):
    """A restock from the scenario tape (live replay driver). Stock goes up through the shared StockLedger."""
    _require_live(ctx)

    def fn(s, c):
        if s.get(Store, body.store_id) is None:
            raise NotFound("Unknown store.")
        SqlStockLedger(s, c.clock).restock(body.store_id, body.sku, body.qty)
        inv = s.get(Inventory, (body.store_id, body.sku))
        emit(s, c, E.INVENTORY, "StockRestocked", entity_type="store_inventory", entity_id=body.store_id,
             version=inv.version if inv else 1, payload={"lines": {body.sku: body.qty}, "restock_id": body.restock_id},
             store_id=body.store_id)
        audit(s, c, p.key, "sim.restock", "store_inventory", body.store_id,
              {"sku": body.sku, "qty": body.qty, "restock_id": body.restock_id})
        return {"ok": True}
    return run_command(request, ctx, p, key, body.model_dump(), fn)
