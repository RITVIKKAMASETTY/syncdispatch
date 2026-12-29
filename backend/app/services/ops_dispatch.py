"""Operations dispatch intelligence: compact, privacy-reduced reads and dry-run decisions for ops tools.

Used by the /api/v1/ops/dispatch/* routes, which the SyncDispatch MCP server calls. Nothing here writes to the
database: ETAs are recomputed in memory and discarded (never committed), recommendations and route plans are dry
runs of the SAME rules the live dispatcher uses (domain.flow / Safety Guard / SmartDispatchPolicy). Manual
assignment (the only write) lives in services/manual_dispatch.py.

Privacy: customer names and address text are never returned; delivery coordinates are rounded to 3 decimals
(about 100 m). All data in this project is synthetic (seeded or simulated), never real customers.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from statistics import mean

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Order, Rider, Store
from app.domain import safety_guard
from app.domain.errors import NotFound, ValidationFailed
from app.domain.states import (
    ACTIVE_ASSIGNMENT_STATUSES,
    DISPATCHABLE_ORDER_STATUSES,
    OPEN_ORDER_STATUSES,
    OrderStatus,
    RiderStatus,
)
from app.services import queries
from app.services.common import active_assignment, ledger_of, plan_trip, refresh_eta
from app.services.travel import current_condition, leg_m, leg_s

ACTIVE = [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]
OPEN = [s.value for s in OPEN_ORDER_STATUSES]
DISPATCHABLE = [s.value for s in DISPATCHABLE_ORDER_STATUSES]
COORD_DECIMALS = 3  # ~110 m: enough to plan with, not a doorstep
DATA_NOTICE = "Synthetic data (seeded / simulated city). Not real customers or real operations."


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _sec(a: datetime | None, b: datetime | None) -> float | None:
    return None if a is None or b is None else round((b - a).total_seconds(), 1)


def _rnd(x: float | None) -> float | None:
    return None if x is None else round(float(x), COORD_DECIMALS)


def parse_order_id(order_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(order_id))
    except ValueError:
        raise ValidationFailed("order_id must be a UUID.", code="INVALID_ORDER_ID")


def load_order(session: Session, order_id: str) -> Order:
    o = session.get(Order, parse_order_id(order_id))
    if o is None:
        raise NotFound(f"Order {order_id} not found.", code="ORDER_NOT_FOUND")
    return o


def load_rider(session: Session, rider_id: str) -> Rider:
    r = session.get(Rider, rider_id)
    if r is None:
        raise NotFound(f"Rider {rider_id} not found.", code="RIDER_NOT_FOUND")
    return r


# ---------------------------------------------------------------- configuration

def dispatch_config(ctx) -> dict:
    """Non-secret dispatch settings (no URLs, credentials or tokens)."""
    s, lim = ctx.settings, ctx.limits
    return {
        "city": s.city_name, "timezone": s.timezone, "dispatch_policy": s.dispatch_policy, "ruleset": s.ruleset,
        "max_orders_per_trip": s.max_orders_per_trip, "offer_timeout_seconds": s.offer_timeout_seconds,
        "rider_return_to_store": s.rider_return_to_store, "routing_mode": s.routing_mode,
        "eta": {"pick_minutes": s.eta_pick_minutes, "handover_minutes": s.eta_handover_minutes,
                "assumed_rider_arrival_minutes": s.eta_assumed_rider_arrival_minutes,
                "ml_display_eta_enabled": s.eta_model_enabled},
        "safety_limits": {"max_planning_speed_kmh": lim.max_planning_speed_kmh,
                          "max_continuous_work_min": lim.max_continuous_work_s / 60,
                          "required_break_min": lim.required_break_s / 60, "max_shift_min": lim.max_shift_s / 60,
                          "caution_factor": lim.caution_factor, "planning_reserve_min": lim.planning_reserve_s / 60,
                          "note": "Assumed project limits, not verified legal limits."},
        "manual_assign_confirm_ttl_s": s.assign_confirm_ttl_s,
        "data_notice": DATA_NOTICE,
    }


# ---------------------------------------------------------------- orders

def order_summary(full: dict) -> dict:
    """Reduce queries.order_out() to what a dispatcher needs; drops address text, customer id and item names."""
    a = full.get("assignment")
    return {
        "order_id": full["id"], "status": full["status"], "store_id": full["store_id"],
        "store_name": full["store_name"],
        "delivery_location": {"lat": _rnd(full["delivery_lat"]), "lng": _rnd(full["delivery_lng"]),
                              "precision": "rounded to ~100 m"},
        "items_count": sum(i["qty"] for i in full["items"]),
        "created_at": full["created_at"], "delivered_at": full["delivered_at"], "cancelled_at": full["cancelled_at"],
        "promised_eta_at": full["first_eta_at"], "current_eta_at": full["eta_at"], "eta_label": full["eta_label"],
        "late": full["late"],
        "waiting_for_rider_since": full["waiting_since"], "waiting_reason": full["waiting_reason"],
        "picking_status": full["picking_status"],
        "assignment": None if a is None else {
            "assignment_id": a["id"], "status": a["status"], "rider_id": a["rider_id"],
            "offered_at": a["offered_at"], "accepted_at": a["accepted_at"], "offer_expires_at": a["expires_at"],
        },
    }


def list_orders(session: Session, ctx, scope: str, store_id: str | None, limit: int) -> dict:
    """scope: active (CONFIRMED..PICKED_UP) or pending (dispatchable, no active assignment)."""
    if scope not in ("active", "pending"):
        raise ValidationFailed("scope must be 'active' or 'pending'.")
    q = select(Order).where(Order.status.in_(DISPATCHABLE if scope == "pending" else OPEN))
    if scope == "pending":
        assigned = select(Assignment.order_id).where(Assignment.status.in_(ACTIVE))
        q = q.where(Order.id.not_in(assigned))
    if store_id:
        q = q.where(Order.store_id == store_id)
    total = session.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = session.execute(q.order_by(Order.created_at).limit(limit)).scalars().all()
    now = ctx.clock.now()
    return {"generated_at": now.isoformat(), "scope": scope, "total": total, "returned": len(rows),
            "orders": [order_summary(x) for x in queries.orders_out(session, list(rows), now)],
            "data_notice": DATA_NOTICE}


def order_detail(session: Session, ctx, order_id: str) -> dict:
    o = load_order(session, order_id)
    now = ctx.clock.now()
    full = queries.orders_out(session, [o], now)[0]
    out = order_summary(full)
    out["timeline"] = full["timeline"]
    out["route"] = {"to_customer_km": o.route_to_customer_km, "to_customer_s": o.route_to_customer_s,
                    "source": full["route_label"]}
    hist = session.execute(select(Assignment).where(Assignment.order_id == o.id)
                           .order_by(Assignment.offered_at)).scalars().all()
    out["assignment_history"] = [{"assignment_id": str(a.id), "rider_id": a.rider_id, "status": a.status,
                                  "policy": a.policy, "offered_at": _iso(a.offered_at),
                                  "ended_at": _iso(a.ended_at), "end_reason": a.end_reason} for a in hist]
    out["generated_at"] = now.isoformat()
    out["data_notice"] = DATA_NOTICE
    return out


# ---------------------------------------------------------------- riders

def _rider_available(r: Rider, now: datetime) -> bool:
    return (r.status == RiderStatus.IDLE.value and r.stopped_at is None
            and (r.paused_until is None or r.paused_until <= now)
            and (r.shift_end_at is None or r.shift_end_at > now))


def _unavailable_reason(r: Rider, now: datetime) -> str | None:
    if r.status != RiderStatus.IDLE.value:
        return f"status is {r.status}"
    if r.stopped_at is not None:
        return "rider stopped for the rest of the shift"
    if r.paused_until is not None and r.paused_until > now:
        return f"paused until {r.paused_until.isoformat()}"
    if r.shift_end_at is not None and r.shift_end_at <= now:
        return "shift has ended"
    return None


def _rider_row(r: Rider, ctx, now: datetime, active: list[Assignment], done_today: int) -> dict:
    led = ledger_of(r)
    lim = ctx.limits
    work_s = led.current_work_seconds(now)
    return {
        "rider_id": r.id, "name": r.name, "status": r.status, "available": _rider_available(r, now),
        "unavailable_reason": _unavailable_reason(r, now),
        "location": {"lat": round(r.lat, 5), "lng": round(r.lng, 5), "point_id": r.point_id,
                     "kind": "saved / last-known point (not live GPS)"},
        "idle_since": _iso(r.idle_since),
        "workload": {
            "active_assignments": len(active),
            "active_order_ids": [str(a.order_id) for a in active],
            "deliveries_completed_today": done_today,
            "continuous_work_min": round(work_s / 60, 1),
            "max_continuous_work_min": round(lim.max_continuous_work_s / 60, 1),
            "shift_min": round(led.current_shift_seconds(now) / 60, 1),
            "max_shift_min": round(lim.max_shift_s / 60, 1),
            "needs_break": safety_guard.needs_break(lim, led, now),
        },
        "shift_end_at": _iso(r.shift_end_at),
    }


def _workloads(session: Session, ctx, rider_ids: list[str]) -> tuple[dict, dict]:
    active: dict[str, list] = {}
    for a in session.execute(select(Assignment).where(Assignment.status.in_(ACTIVE),
                                                     Assignment.rider_id.in_(rider_ids))).scalars():
        active.setdefault(a.rider_id, []).append(a)
    since = ctx.clock.now() - timedelta(hours=24)
    done = dict(session.execute(select(Assignment.rider_id, func.count()).where(
        Assignment.rider_id.in_(rider_ids), Assignment.status == "COMPLETED", Assignment.completed_at >= since)
        .group_by(Assignment.rider_id)).all())
    return active, done


def list_riders(session: Session, ctx, scope: str, limit: int) -> dict:
    if scope not in ("available", "all"):
        raise ValidationFailed("scope must be 'available' or 'all'.")
    now = ctx.clock.now()
    riders = session.execute(select(Rider).order_by(Rider.idle_since.nulls_last(), Rider.id)).scalars().all()
    if scope == "available":
        riders = [r for r in riders if _rider_available(r, now)]
    total = len(riders)
    riders = riders[:limit]
    active, done = _workloads(session, ctx, [r.id for r in riders])
    counts: dict[str, int] = {}
    for r in session.execute(select(Rider.status)).scalars():
        counts[r] = counts.get(r, 0) + 1
    return {"generated_at": now.isoformat(), "scope": scope, "total": total, "returned": len(riders),
            "status_counts": counts,
            "riders": [_rider_row(r, ctx, now, active.get(r.id, []), done.get(r.id, 0)) for r in riders],
            "data_notice": DATA_NOTICE}


def rider_detail(session: Session, ctx, rider_id: str) -> dict:
    r = load_rider(session, rider_id)
    now = ctx.clock.now()
    active, done = _workloads(session, ctx, [r.id])
    out = _rider_row(r, ctx, now, active.get(r.id, []), done.get(r.id, 0))
    recent = session.execute(select(Assignment).where(Assignment.rider_id == r.id)
                             .order_by(Assignment.offered_at.desc()).limit(10)).scalars().all()
    out["recent_assignments"] = [{
        "assignment_id": str(a.id), "order_id": str(a.order_id), "status": a.status, "policy": a.policy,
        "offered_at": _iso(a.offered_at), "accepted_at": _iso(a.accepted_at), "completed_at": _iso(a.completed_at),
        "end_reason": a.end_reason, "planned_trip_min": round((a.plan_to_store_s + a.plan_wait_s + a.plan_to_customer_s
                                                               + a.plan_handover_s) / 60, 1),
        "actual_trip_min": round((a.completed_at - a.accepted_at).total_seconds() / 60, 1)
        if a.completed_at and a.accepted_at else None} for a in recent]
    out["generated_at"] = now.isoformat()
    out["data_notice"] = DATA_NOTICE
    return out


# ---------------------------------------------------------------- rider evaluation (shared by recommend + preview)

def evaluate_candidates(ctx, prep, rider_ids: list[str] | None = None) -> dict:
    """Plan the full road trip and run the Safety Guard for idle candidates of a dispatch.prepare() snapshot.
    Read-only: no locks, no writes. Returns condition info and one row per evaluated rider."""
    from app.services.dispatch import _return_leg

    with ctx.session_factory() as s:
        o = s.get(Order, prep.order_id)
        state = current_condition(s)
        now = ctx.clock.now()
        profile = ctx.planner.profile(state)
        cust = prep.to_customer.for_profile(profile) if prep.to_customer else None
        ret = _return_leg(prep, profile)
        v2 = ctx.settings.ruleset == "v2"
        rows = []
        cands = [c for c in prep.candidates if rider_ids is None or c.rider_id in rider_ids]
        riders = {r.id: r for r in s.execute(select(Rider).where(
            Rider.id.in_([c.rider_id for c in cands]))).scalars()}
        for rank, c in enumerate(prep.candidates):
            if rider_ids is not None and c.rider_id not in rider_ids:
                continue
            r = riders.get(c.rider_id)
            legs = prep.to_store.get(c.rider_id)
            cell = legs.for_profile(profile) if legs else None
            row = {"rider_id": c.rider_id, "baseline_rank": rank + 1, "idle_since": _iso(c.idle_since),
                   "allowed": False, "reasons": []}
            if r is None:
                row["reasons"] = ["rider_missing"]
            elif leg_s(cust) is None:
                row["reasons"] = ["no_road_time_store_to_customer"]
            elif leg_s(cell) is None:
                row["reasons"] = ["no_road_time_rider_to_store"]
            else:
                if v2:
                    from app.services.closures_live import allowed
                    if not allowed(ctx, c.location, prep.store_pt, leg_m(cell)):
                        row["reasons"] = ["closure_hold"]
                        rows.append(row)
                        continue
                trip = plan_trip(ctx, o, leg_s(cell), leg_m(cell), state, now, return_leg=ret)
                dec = safety_guard.check(ctx.limits, ledger_of(r), trip, now, phase="offer",
                                         available_until=r.shift_end_at)
                led = ledger_of(r)
                row.update({
                    "allowed": dec.allowed, "reasons": list(dec.reasons),
                    "to_store_min": round(trip.to_store_s / 60, 1) if trip else None,
                    "to_store_km": round(leg_m(cell) / 1000, 2),
                    "wait_at_store_min": round(trip.wait_at_store_s / 60, 1) if trip else None,
                    "to_customer_min": round(trip.to_customer_s / 60, 1) if trip else None,
                    "handover_min": round(trip.handover_s / 60, 1) if trip else None,
                    "estimated_delivery_in_min": round((trip.to_store_s + trip.wait_at_store_s + trip.to_customer_s
                                                        + trip.handover_s) / 60, 1) if trip else None,
                    "cautious_trip_min": round(dec.cautious_trip_s / 60, 1) if dec.cautious_trip_s else None,
                    "trip_km": round(trip.distance_km, 2) if trip else None,
                    "continuous_work_min": round(led.current_work_seconds(now) / 60, 1),
                    "route_source": getattr(cell, "source", None),
                    "eta_estimated_at": _iso(now + timedelta(seconds=trip.to_store_s + trip.wait_at_store_s
                                                             + trip.to_customer_s + trip.handover_s)) if trip else None,
                })
            rows.append(row)
    return {"order_id": str(prep.order_id), "condition": state.condition, "profile": profile, "rows": rows,
            "evaluated_at": now.isoformat()}


def _prepare(ctx, order_id: str):
    """dispatch.prepare() with domain errors instead of skip flags (network call: road table for candidates)."""
    from app.services.common import Deferred
    from app.services.dispatch import prepare

    oid = parse_order_id(order_id)
    try:
        prep = prepare(ctx, oid)
    except Deferred:
        raise NotFound(f"Order {order_id} not found.", code="ORDER_NOT_FOUND")
    if prep.skip == "not_dispatchable":
        with ctx.session_factory() as s:
            st = s.get(Order, oid).status
        from app.domain.errors import Conflict
        raise Conflict(f"Order {order_id} is {st}; only CONFIRMED, PICKING or PACKED orders can get a rider.",
                       code="ORDER_NOT_DISPATCHABLE", details={"status": st})
    if prep.skip == "already_assigned":
        from app.domain.errors import Conflict
        with ctx.session_factory() as s:
            a = active_assignment(s, oid)
        raise Conflict(f"Order {order_id} already has an active assignment.", code="ORDER_ALREADY_ASSIGNED",
                       details={"rider_id": a.rider_id if a else None, "assignment_status": a.status if a else None})
    return prep


def recommend_rider(ctx, order_id: str, top: int) -> dict:
    """Rank SAFE idle riders by estimated delivery time, then lower continuous work, then longest idle.
    Also reports what the live baseline dispatcher would pick (longest idle that passes the Safety Guard)."""
    prep = _prepare(ctx, order_id)
    ev = evaluate_candidates(ctx, prep)
    safe = [r for r in ev["rows"] if r["allowed"]]
    blocked = [r for r in ev["rows"] if not r["allowed"]]
    safe.sort(key=lambda r: (r["estimated_delivery_in_min"], r["continuous_work_min"], r["baseline_rank"]))
    baseline = min(safe, key=lambda r: r["baseline_rank"]) if safe else None
    best = safe[0] if safe else None
    reasoning = []
    if best:
        reasoning.append(
            f"{best['rider_id']} gives the earliest estimated delivery: {best['to_store_min']} min to the store "
            f"({best['to_store_km']} km by road), {best['wait_at_store_min']} min waiting for the bag, "
            f"{best['to_customer_min']} min to the customer, about {best['estimated_delivery_in_min']} min in total.")
        reasoning.append(f"Workload: {best['continuous_work_min']} min of continuous work so far "
                         f"(limit {round(ctx.limits.max_continuous_work_s / 60)} min); the Safety Guard allows this trip.")
        if len(safe) > 1:
            nxt = safe[1]
            reasoning.append(f"Next best is {nxt['rider_id']} at about {nxt['estimated_delivery_in_min']} min "
                             f"({round(nxt['estimated_delivery_in_min'] - best['estimated_delivery_in_min'], 1)} min later).")
        if baseline and baseline["rider_id"] != best["rider_id"]:
            reasoning.append(f"The live baseline rule (longest idle first) would pick {baseline['rider_id']}, "
                             f"about {round(baseline['estimated_delivery_in_min'] - best['estimated_delivery_in_min'], 1)}"
                             f" min slower for this order.")
    else:
        reasoning.append("No idle rider can take this order safely right now"
                         + (" (no idle riders)." if not ev["rows"] else "; see blocked riders for reasons."))
    return {
        "order_id": ev["order_id"], "evaluated_at": ev["evaluated_at"], "condition": ev["condition"],
        "recommended": best, "alternatives": safe[1:top], "baseline_choice": baseline,
        "blocked_riders": blocked[:top], "candidates_evaluated": len(ev["rows"]),
        "riders_excluded_after_decline": prep.excluded_idle,
        "reasoning": reasoning,
        "method": "Full road trip (rider -> store -> customer, plus return leg if enabled) planned with live road "
                  "times, Safety Guard checked; ranked by estimated delivery time, then continuous work, then idle time.",
        "estimate_notice": "Times are planning ESTIMATES, not actual delivery times.",
    }


# ---------------------------------------------------------------- ETA

def _eta_now(session: Session, ctx, o: Order) -> dict:
    """Recompute the formula ETA in memory (the live refresh_eta rule). Caller must roll back, never commit."""
    a = active_assignment(session, o.id)
    refresh_eta(session, ctx, o, a)
    info = o.eta_info or {}
    return {"eta_at": o.eta_at, "label": o.eta_label, "assignment_status": a.status if a else None,
            "planned_travel_s": info.get("planned_travel_s"), "handover_s": info.get("handover_s"),
            "condition": info.get("condition"), "route_source": info.get("source"), "factor": info.get("factor")}


def calculate_eta(session: Session, ctx, order_id: str) -> dict:
    o = load_order(session, order_id)
    now = ctx.clock.now()
    base = {"order_id": str(o.id), "status": o.status, "generated_at": now.isoformat(),
            "promised_eta_at": _iso(o.first_eta_at), "created_at": _iso(o.created_at)}
    if o.status == OrderStatus.DELIVERED.value:
        late = _sec(o.first_eta_at, o.delivered_at)
        return {**base, "kind": "actual", "delivered_at": _iso(o.delivered_at),
                "actual_delivery_min": round(_sec(o.created_at, o.delivered_at) / 60, 1),
                "late_by_min": round(late / 60, 1) if late is not None and late > 0 else 0.0,
                "note": "Delivered: this is the ACTUAL recorded delivery time, not an estimate."}
    if o.status == OrderStatus.CANCELLED.value:
        return {**base, "kind": "none", "note": "Order cancelled: no ETA."}
    with session.no_autoflush:
        e = _eta_now(session, ctx, o)
    session.rollback()
    eta = e["eta_at"]
    return {**base, "kind": "estimate", "eta_label": e["label"], "estimated_eta_at": _iso(eta),
            "minutes_from_now": round((eta - now).total_seconds() / 60, 1) if eta else None,
            "projected_late_by_min": round(max(0.0, (eta - o.first_eta_at).total_seconds()) / 60, 1)
            if eta and o.first_eta_at else None,
            "components": {"assignment_status": e["assignment_status"],
                           "planned_ride_to_customer_min": round(e["planned_travel_s"] / 60, 1) if e["planned_travel_s"] else None,
                           "handover_min": round(e["handover_s"] / 60, 1) if e["handover_s"] else None,
                           "travel_condition": e["condition"], "time_of_day_factor": e["factor"],
                           "route_source": e["route_source"]},
            "method": "Formula ETA (live rule): max(remaining picking, rider arrival at store) + planned road time "
                      "store -> customer for the current travel condition and time of day + handover.",
            "note": "ESTIMATE. 'planned' = rider and route known; 'estimate' = rider arrival assumed."}


def _history(session: Session, store_id: str | None = None, limit: int = 2000) -> list[float]:
    """Residuals (actual delivered - first promised ETA, seconds) of delivered orders, newest first."""
    q = select(Order.delivered_at, Order.first_eta_at).where(
        Order.status == "DELIVERED", Order.first_eta_at.is_not(None), Order.delivered_at.is_not(None))
    if store_id:
        q = q.where(Order.store_id == store_id)
    rows = session.execute(q.order_by(Order.delivered_at.desc()).limit(limit)).all()
    return [(d - f).total_seconds() for d, f in rows]


MIN_HISTORY = 10


def predict_eta(session: Session, ctx, order_id: str) -> dict:
    """Formula ETA + a bias correction learned from this database's delivered orders (store first, else all).
    Transparent baseline model; no ML model is used unless a trained, selected one is present."""
    from app.ml.common import MODELS_DIR
    o = load_order(session, order_id)
    now = ctx.clock.now()
    out = {"order_id": str(o.id), "status": o.status, "generated_at": now.isoformat(),
           "promised_eta_at": _iso(o.first_eta_at)}
    if o.status in (OrderStatus.DELIVERED.value, OrderStatus.CANCELLED.value):
        return {**out, "kind": "none", "delivered_at": _iso(o.delivered_at),
                "note": "Order is finished; nothing to predict. Use calculate_delivery_eta for the actual time."}
    store_res, all_res = _history(session, o.store_id), _history(session)
    with session.no_autoflush:
        e = _eta_now(session, ctx, o)
    session.rollback()
    if len(store_res) >= MIN_HISTORY:
        res, scope = store_res, f"store {o.store_id}"
    elif len(all_res) >= MIN_HISTORY:
        res, scope = all_res, "all stores"
    else:
        res, scope = [], None
    corr = mean(res) if res else 0.0
    mae_formula = mean(abs(x) for x in res) if res else None
    mae_corrected = mean(abs(x - corr) for x in res) if res else None
    formula_eta = e["eta_at"]
    predicted = formula_eta + timedelta(seconds=corr) if formula_eta else None
    if predicted and e["planned_travel_s"]:
        predicted = max(predicted, now + timedelta(seconds=e["planned_travel_s"] + (e["handover_s"] or 0)))
    selected = (MODELS_DIR / "eta-selected.json")
    ml_state = ("a trained model selection file exists, but the live system uses it only for the display ETA when "
                "ETA_MODEL_ENABLED=true" if selected.exists() else "no trained ETA model is present in this deployment")
    return {**out, "kind": "prediction",
            "predicted_eta_at": _iso(predicted), "formula_eta_at": _iso(formula_eta),
            "minutes_from_now": round((predicted - now).total_seconds() / 60, 1) if predicted else None,
            "correction_min": round(corr / 60, 2),
            "model": {"type": "historical_bias_correction" if res else "formula_only",
                      "history_scope": scope, "history_orders": len(res),
                      "in_sample_mae_formula_min": round(mae_formula / 60, 2) if mae_formula is not None else None,
                      "in_sample_mae_corrected_min": round(mae_corrected / 60, 2) if mae_corrected is not None else None,
                      "validated": False,
                      "ml_model": ml_state,
                      "customer_eta_at_shown": _iso(o.customer_eta_at),
                      "customer_eta_source": (o.customer_eta_info or {}).get("source")},
            "note": ("PREDICTION (estimate). Transparent baseline: formula ETA plus the average lateness of past "
                     "delivered orders. Error figures are in-sample, NOT a validated accuracy claim."
                     if res else f"PREDICTION = formula ETA: fewer than {MIN_HISTORY} delivered orders with a promised "
                                 "ETA to learn a correction from.")}


# ---------------------------------------------------------------- delays

def detect_delays(session: Session, ctx, grace_min: float, wait_min: float, limit: int) -> dict:
    now = ctx.clock.now()
    orders = session.execute(select(Order).where(Order.status.in_(OPEN)).order_by(Order.created_at)).scalars().all()
    flagged = []
    with session.no_autoflush:
        for o in orders:
            reasons, sev = [], 0
            promised = o.first_eta_at
            if promised and now > promised:
                reasons.append(f"Past the promised time by {round((now - promised).total_seconds() / 60, 1)} min.")
                sev = max(sev, 3)
            e = _eta_now(session, ctx, o)
            eta = e["eta_at"]
            if promised and eta and (eta - promised).total_seconds() > grace_min * 60 and now <= promised:
                reasons.append(f"Current estimate {eta.strftime('%H:%M')} is "
                               f"{round((eta - promised).total_seconds() / 60, 1)} min after the promise "
                               f"{promised.strftime('%H:%M')}.")
                sev = max(sev, 2)
            if o.dispatch_waiting_since and (now - o.dispatch_waiting_since).total_seconds() > wait_min * 60:
                reasons.append(f"Waiting for a rider for {round((now - o.dispatch_waiting_since).total_seconds() / 60, 1)}"
                               f" min ({o.dispatch_wait_reason or 'no reason recorded'}).")
                sev = max(sev, 2)
            a = active_assignment(session, o.id)
            if a is not None and a.status == "OFFERED" and (now - a.offered_at).total_seconds() > 60:
                reasons.append(f"Offer to rider {a.rider_id} not accepted after "
                               f"{round((now - a.offered_at).total_seconds() / 60, 1)} min.")
                sev = max(sev, 1)
            if o.status in ("CONFIRMED", "PICKING"):
                started = o.picking_started_at or o.created_at
                over = (now - started).total_seconds() - ctx.settings.eta_pick_minutes * 60 * 1.5
                if over > 0:
                    reasons.append(f"Picking is {round(over / 60, 1)} min over 1.5x the planned picking time.")
                    sev = max(sev, 1)
            if reasons:
                flagged.append({"order_id": str(o.id), "status": o.status, "store_id": o.store_id,
                                "severity": {3: "late", 2: "at_risk", 1: "watch"}[sev], "_sev": sev,
                                "promised_eta_at": _iso(promised), "estimated_eta_at": _iso(eta),
                                "rider_id": a.rider_id if a else None, "reasons": reasons})
    session.rollback()
    flagged.sort(key=lambda f: (-f["_sev"], f["promised_eta_at"] or ""))
    for f in flagged:
        f.pop("_sev")
    return {"generated_at": now.isoformat(), "open_orders_checked": len(orders), "flagged": len(flagged),
            "orders": flagged[:limit],
            "rules": {"late": "now is past the promised (first) ETA",
                      "at_risk": f"current estimate exceeds the promise by more than {grace_min} min, or waiting for "
                                 f"a rider longer than {wait_min} min",
                      "watch": "offer not accepted after 1 min, or picking over 1.5x the planned picking time"},
            "note": "Estimates come from the live formula ETA rule recomputed now; promised = first ETA shown.",
            "data_notice": DATA_NOTICE}


# ---------------------------------------------------------------- metrics

def _metrics(session: Session, ctx, start: datetime, end: datetime, store_id: str | None,
             policy: str | None = None) -> dict:
    q = select(Order).where(Order.created_at >= start, Order.created_at < end)
    if store_id:
        q = q.where(Order.store_id == store_id)
    orders = session.execute(q).scalars().all()
    ids = [o.id for o in orders]
    first_offer, first_policy, busy = {}, {}, []
    if ids:
        for a in session.execute(select(Assignment).where(Assignment.order_id.in_(ids))
                                 .order_by(Assignment.offered_at)).scalars():
            if a.order_id not in first_offer:
                first_offer[a.order_id] = a.offered_at
            if a.status in ("ACCEPTED", "AT_STORE", "COLLECTED", "COMPLETED") or a.accepted_at:
                first_policy.setdefault(a.order_id, a.policy)
    if policy is not None:
        orders = [o for o in orders if first_policy.get(o.id) == policy]
    delivered = [o for o in orders if o.status == "DELIVERED" and o.delivered_at]
    dispatch_s = [(first_offer[o.id] - o.created_at).total_seconds() for o in orders if o.id in first_offer]
    deliver_s = [(o.delivered_at - o.created_at).total_seconds() for o in delivered]
    with_eta = [o for o in delivered if o.first_eta_at]
    on_time = [o for o in with_eta if o.delivered_at <= o.first_eta_at]
    late_open = [o for o in orders if o.status in OPEN and o.first_eta_at and ctx.clock.now() > o.first_eta_at]
    # utilisation: rider busy time (accepted -> completed/ended, clipped to the window) / on-duty rider time
    on_duty = session.execute(select(func.count()).select_from(Rider).where(
        Rider.status != RiderStatus.OFF_DUTY.value)).scalar_one()
    for a in session.execute(select(Assignment).where(Assignment.accepted_at.is_not(None),
                                                     Assignment.accepted_at < end)).scalars():
        stop = a.completed_at or a.ended_at or min(end, ctx.clock.now())
        s0, s1 = max(a.accepted_at, start), min(stop, end)
        if s1 > s0:
            busy.append((s1 - s0).total_seconds())
    window_s = (end - start).total_seconds()
    util = (sum(busy) / (on_duty * window_s)) if on_duty and window_s > 0 and policy is None else None
    busy_now = session.execute(select(func.count()).select_from(Rider).where(
        Rider.status.in_([RiderStatus.BUSY.value, RiderStatus.RETURNING.value]))).scalar_one()
    return {
        "orders_processed": len(orders),
        "delivered": len(delivered),
        "cancelled": sum(o.status == "CANCELLED" for o in orders),
        "open": sum(o.status in OPEN for o in orders),
        "avg_dispatch_time_min": round(mean(dispatch_s) / 60, 2) if dispatch_s else None,
        "avg_delivery_time_min": round(mean(deliver_s) / 60, 2) if deliver_s else None,
        "on_time_pct": round(100 * len(on_time) / len(with_eta), 1) if with_eta else None,
        "delayed_orders": (len(with_eta) - len(on_time)) + len(late_open),
        "delayed_delivered": len(with_eta) - len(on_time),
        "delayed_open": len(late_open),
        "rider_utilisation_pct": round(100 * util, 1) if util is not None else None,
        "riders_on_duty_now": on_duty,
        "riders_busy_now": busy_now,
    }


METRIC_DIRECTION = {"avg_dispatch_time_min": -1, "avg_delivery_time_min": -1, "on_time_pct": 1,
                    "delayed_orders": -1, "rider_utilisation_pct": 1, "orders_processed": 1, "delivered": 1}


def dispatch_metrics(session: Session, ctx, window_min: int, store_id: str | None) -> dict:
    now = ctx.clock.now()
    start = now - timedelta(minutes=window_min)
    m = _metrics(session, ctx, start, now, store_id)
    return {"window": {"start": start.isoformat(), "end": now.isoformat(), "minutes": window_min,
                       "store_id": store_id}, "metrics": m,
            "definitions": {
                "avg_dispatch_time_min": "order created -> first rider offer, orders created in the window",
                "avg_delivery_time_min": "order created -> delivered, delivered orders created in the window",
                "on_time_pct": "delivered at or before the first promised ETA",
                "delayed_orders": "delivered after the promise + open orders already past it",
                "rider_utilisation_pct": "rider time on accepted trips in the window / (riders on duty now x window); "
                                         "approximate: uses riders on duty NOW as the denominator"},
            "data_notice": DATA_NOTICE}


def compare_performance(session: Session, ctx, window_min: int, baseline: str, store_id: str | None) -> dict:
    now = ctx.clock.now()
    cur_start = now - timedelta(minutes=window_min)
    out = {"generated_at": now.isoformat(), "baseline": baseline, "window_minutes": window_min,
           "store_id": store_id, "data_notice": DATA_NOTICE}
    if baseline == "previous_window":
        cur = _metrics(session, ctx, cur_start, now, store_id)
        prev = _metrics(session, ctx, cur_start - timedelta(minutes=window_min), cur_start, store_id)
        a, b, label_a, label_b = cur, prev, "current_window", "previous_window"
        out["periods"] = {"current_window": {"start": cur_start.isoformat(), "end": now.isoformat()},
                          "previous_window": {"start": (cur_start - timedelta(minutes=window_min)).isoformat(),
                                              "end": cur_start.isoformat()}}
    elif baseline == "policy":
        pols = sorted({p for p in session.execute(select(Assignment.policy).where(
            Assignment.offered_at >= cur_start)).scalars()})
        groups = {p: _metrics(session, ctx, cur_start, now, store_id, policy=p) for p in pols}
        out["groups"] = groups
        base_name = "longest_idle" if "longest_idle" in groups else (pols[0] if pols else None)
        others = [p for p in pols if p != base_name]
        if base_name is None or not others:
            out["comparison"] = []
            out["summary"] = ("Need orders handled by at least two dispatch policies in the window to compare "
                              f"(found: {pols or 'none'}).")
            return out
        a, b, label_a, label_b = groups[others[0]], groups[base_name], others[0], base_name
    else:
        raise ValidationFailed("baseline must be 'previous_window' or 'policy'.")
    rows = []
    for k, d in METRIC_DIRECTION.items():
        va, vb = a.get(k), b.get(k)
        if va is None or vb is None:
            verdict, delta = "no_data", None
        else:
            delta = round(va - vb, 2)
            verdict = "unchanged" if delta == 0 else ("improved" if delta * d > 0 else "regressed")
        rows.append({"metric": k, label_a: va, label_b: vb, "change": delta, "verdict": verdict})
    out.update({"compared": label_a, "against": label_b, label_a: a, label_b: b, "comparison": rows})
    small = min(a["orders_processed"], b["orders_processed"])
    out["summary"] = (f"{label_a} vs {label_b}: " + ", ".join(f"{r['metric']} {r['verdict']}" for r in rows
                                                              if r["verdict"] in ("improved", "regressed"))
                      or f"{label_a} vs {label_b}: no measurable change.")
    if small < 20:
        out["caution"] = f"Only {small} orders on the smaller side: differences are not statistically meaningful."
    return out


# ---------------------------------------------------------------- route optimisation (dry run)

def optimise_routes(ctx, store_id: str | None) -> dict:
    """Dry run of the live SmartDispatchPolicy on the current state: never commits anything.
    Selected plan = full method without just-in-time holding (every match is shown now). Alternative plan = the
    same optimal matcher without batching (one order per trip), to show what pairing orders changes."""
    from app.services.smart_dispatch import snapshot
    from app.sim.smart_policy import PlanView, make_policy

    sel_pol, alt_pol = make_policy("smart-no-jit"), make_policy("C-matching")
    view, state, roads = snapshot(ctx, sel_pol.cfg)
    if store_id:
        view = PlanView(view.ctx, tuple(o for o in view.orders if o.store == store_id), view.riders, view.now_s)
    profile = view.ctx.profile
    now = ctx.clock.now()
    res = sel_pol.plan(view)
    alt = alt_pol.plan(view)
    orders = {o.id: o for o in view.orders}
    riders = {r.id: r for r in view.riders}

    def legs_for(off) -> list[dict]:
        r = riders[off.rider_id]
        pts = [("rider " + r.id, r.location), ("store " + off.calc.store, off.calc.store)]
        pts += [(f"customer of {oid[:8]}", orders[oid].point) for oid in off.orders]
        out = []
        for (na, a), (nb, b) in zip(pts, pts[1:]):
            lg = roads.leg(profile, a, b)
            out.append({"from": na, "to": nb, "base_road_min": round(lg[0] / 60, 1) if lg else None,
                        "road_km": round(lg[1] / 1000, 2) if lg else None})
        return out

    def plan_out(off) -> dict:
        c = off.calc
        return {"rider_id": off.rider_id, "store_id": c.store, "drop_sequence": list(off.orders),
                "batched": len(off.orders) == 2,
                "rider_to_store_min": round(c.to_store_s / 60, 1),
                "leave_store_in_min": round(c.leave_s / 60, 1),
                "delivery_in_min": {o: round(t / 60, 1) for o, t in c.completion.items()},
                "estimated_delivery_at": {o: _iso(now + timedelta(seconds=t)) for o, t in c.completion.items()},
                "trip_km": round(c.plan.distance_km, 2),
                "rider_busy_min": round(c.busy_s / 60, 1),
                "legs": legs_for(off),
                "safety_guard": {"allowed": off.decision.allowed,
                                 "cautious_trip_min": round((off.decision.cautious_trip_s or 0) / 60, 1)},
                "score": off.explanation.get("score"), "score_parts": off.explanation.get("score_parts"),
                "pair": off.explanation.get("pair"),
                "alternative_riders": off.explanation.get("alternatives"),
                "rejected_riders": off.explanation.get("rejected_riders")}

    def totals(r) -> dict:
        comp = [t for off in r.offers for t in off.calc.completion.values()]
        return {"orders_matched": len(comp), "trips": len(r.offers),
                "avg_delivery_in_min": round(mean(comp) / 60, 2) if comp else None,
                "total_rider_busy_min": round(sum(off.calc.busy_s for off in r.offers) / 60, 1),
                "total_km": round(sum(off.calc.plan.distance_km for off in r.offers), 2)}

    st, at = totals(res), totals(alt)
    why = []
    if not view.orders:
        why.append("No orders are waiting for a rider" + (f" at store {store_id}." if store_id else "."))
    elif not res.offers:
        why.append("No safe match is possible right now (no idle rider passes the Safety Guard, or no road data).")
    else:
        why.append(f"Optimal rider-trip matching ({res.stats.get('method')}) over {len(view.riders)} riders and "
                   f"{len(view.orders)} waiting orders, minimising a score of predicted delivery time, rider idle and "
                   "wait costs; unsafe trips are impossible.")
        pairs = sum(len(o.orders) == 2 for o in res.offers)
        if pairs:
            why.append(f"{pairs} trip(s) carry two nearby orders from the same store; each pair was kept only "
                       "because it beats two separate trips under the safe-batching rules.")
        if st["orders_matched"] and at["orders_matched"]:
            if st["total_rider_busy_min"] < at["total_rider_busy_min"] or st["orders_matched"] > at["orders_matched"]:
                why.append(f"Compared with one order per trip: {st['orders_matched']} vs {at['orders_matched']} orders "
                           f"matched, {st['total_rider_busy_min']} vs {at['total_rider_busy_min']} rider-minutes, "
                           f"average delivery {st['avg_delivery_in_min']} vs {at['avg_delivery_in_min']} min.")
            else:
                why.append("Batching did not change the plan this time (no pair beat two solo trips).")
    return {
        "generated_at": now.isoformat(), "dry_run": True, "store_id": store_id, "travel_condition": state.condition,
        "waiting_orders": len(view.orders), "riders_considered": len(view.riders),
        "riders_idle_now": sum(r.idle for r in view.riders),
        "selected_plan": {"policy": "smart (no just-in-time hold)", "totals": st,
                          "trips": [plan_out(o) for o in res.offers]},
        "alternative_plan": {"policy": "optimal matching, one order per trip (no batching)", "totals": at,
                             "trips": [plan_out(o) for o in alt.offers]},
        "unmatched_orders": {o: r for o, r in res.waiting_reasons.items()},
        "later_matches": dict(sel_pol.tentative),
        "why_selected": why,
        "method": "Live SmartDispatchPolicy: Hungarian algorithm (scipy linear_sum_assignment) over riders x trips, "
                  "trips of 1-2 orders with both drop orders tried, Safety Guard on every trip. Road times from the "
                  "local all-to-all matrices built from OSRM (OpenStreetMap roads), adjusted for condition and time of day.",
        "notice": "DRY RUN: nothing was assigned. Times are planning estimates.",
    }
