"""Step 5 routes: rider standby suggestion (own only), store forecast (own store only), operations forecast view.
A suggestion is never an order: declining has no penalty and does not reset idle time. Accepting rides the rider to
that store like a returning rider (available on arrival; "I am at the store" ends it)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Rider, StandbyAdvice
from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import ErrorResponse
from app.domain import safety_guard
from app.domain.errors import Conflict, NotFound
from app.domain.safety_guard import TripPlan
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, RiderStatus
from app.services import forecasting
from app.services.common import audit, ledger_of, set_rider_status

router = APIRouter(tags=["forecast and standby"])
ERR = {403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}
STALE_S = 600


def _advice_out(a: StandbyAdvice | None) -> dict:
    if a is None:
        return {"advice": None}
    return {"advice": {"id": str(a.id), "store_id": a.store_id, "status": a.status, "message": a.message,
                       "travel_min": round(a.travel_s / 60, 1), "reason": a.reason, "created_at": a.created_at.isoformat()}}


@router.get("/rider/standby", responses=ERR)
def my_standby(p: Principal = Depends(require("rider")), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Own suggestion only. Paused (none shown) when the forecast is older than 10 minutes."""
    now = ctx.clock.now()
    if forecasting.latest(session, STALE_S, now) is None:
        return {"advice": None, "paused": "forecast unavailable or older than 10 minutes"}
    a = session.execute(select(StandbyAdvice).where(StandbyAdvice.rider_id == p.subject, StandbyAdvice.status == "SUGGESTED",
                                                    StandbyAdvice.created_at >= now - timedelta(seconds=STALE_S))
                        .order_by(StandbyAdvice.created_at.desc()).limit(1)).scalars().first()
    return _advice_out(a)


def _decide(advice_id: str, rider_id: str, accept: bool, s: Session, c) -> dict:
    try:
        a = s.get(StandbyAdvice, uuid.UUID(advice_id), with_for_update=True)
    except ValueError:
        a = None
    if a is None or a.rider_id != rider_id:
        raise NotFound("Suggestion not found.")
    if a.status != "SUGGESTED":
        raise Conflict(f"This suggestion is {a.status.lower()}.", code="ADVICE_NOT_OPEN")
    now = c.clock.now()
    if not accept:
        a.status, a.decided_at, a.version = "DECLINED", now, a.version + 1  # no penalty, idle time unchanged
        audit(s, c, f"rider:{rider_id}", "standby.decline", "standby_advice", a.id)
        return _advice_out(a)
    r = s.get(Rider, rider_id, with_for_update=True)
    busy = s.execute(select(Assignment.id).where(Assignment.rider_id == rider_id, Assignment.status.in_(
        [x.value for x in ACTIVE_ASSIGNMENT_STATUSES]))).first()
    if r.status != RiderStatus.IDLE.value or busy:  # a real order replaces advice that has not started
        a.status, a.decided_at = "EXPIRED", now
        raise Conflict("You have a task now, so this suggestion no longer applies.", code="ADVICE_REPLACED")
    plan = TripPlan(distance_km=a.distance_m / 1000, to_store_s=a.travel_s, wait_at_store_s=0.0, to_customer_s=0.0,
                    handover_s=0.0, orders=0)
    dec = safety_guard.check(c.limits, ledger_of(r), plan, now, phase="offer", available_until=r.shift_end_at)
    if not dec.allowed:
        a.status, a.decided_at = "EXPIRED", now
        raise Conflict("This move is not safe any more: " + ", ".join(dec.reasons), code="ADVICE_UNSAFE")
    set_rider_status(s, c, r, RiderStatus.RETURNING, reason="standby_move")
    r.return_store_id, r.return_eta_at = a.store_id, now + timedelta(seconds=a.travel_s)
    a.status, a.decided_at, a.version = "ACCEPTED", now, a.version + 1
    audit(s, c, f"rider:{rider_id}", "standby.accept", "standby_advice", a.id, {"store_id": a.store_id})
    return _advice_out(a)


@router.post("/rider/standby/{advice_id}/accept", responses=ERR)
def accept(advice_id: str, request: Request, p: Principal = Depends(require("rider")), key: str = Depends(idempotency_key),
           ctx=Depends(get_ctx)):
    return run_command(request, ctx, p, key, {"advice_id": advice_id, "a": 1}, lambda s, c: _decide(advice_id, p.subject, True, s, c))


@router.post("/rider/standby/{advice_id}/decline", responses=ERR)
def decline(advice_id: str, request: Request, p: Principal = Depends(require("rider")), key: str = Depends(idempotency_key),
            ctx=Depends(get_ctx)):
    return run_command(request, ctx, p, key, {"advice_id": advice_id, "a": 0}, lambda s, c: _decide(advice_id, p.subject, False, s, c))


@router.get("/store/forecast", responses=ERR)
def store_forecast(p: Principal = Depends(require("store")), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Own store only: rush warning (expected pickups vs packing capacity) and low-stock risk. Warnings only."""
    f = forecasting.latest(session, STALE_S, ctx.clock.now())
    if f is None:
        return {"available": False}
    st = (f.payload.get("stores") or {}).get(p.subject)
    return {"available": True, "created_at": f.created_at.isoformat(), "model": f.model, "store": st}


@router.get("/ops/forecast", responses=ERR)
def ops_forecast(_: Principal = Depends(require("ops")), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Hotspot cells, expected pickups / need / gap per store, standby suggestions and their decisions, model source."""
    now = ctx.clock.now()
    f = forecasting.latest(session, 10 ** 9, now)
    adv = session.execute(select(StandbyAdvice).order_by(StandbyAdvice.created_at.desc()).limit(30)).scalars().all()
    return {"forecast": None if f is None else {"id": f.id, "created_at": f.created_at.isoformat(), "model": f.model,
                                                "stale": (now - f.created_at).total_seconds() > STALE_S, **f.payload},
            "advice": [{"id": str(a.id), "rider_id": a.rider_id, "store_id": a.store_id, "status": a.status,
                        "travel_min": round(a.travel_s / 60, 1), "why": a.reason, "created_at": a.created_at.isoformat()}
                       for a in adv]}
