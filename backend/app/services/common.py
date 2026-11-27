"""Shared helpers for services: alerts, audit, rider ledger, ETA refresh, dispatch triggers."""
from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Alert, Assignment, AuditLog, Order, Rider, Store
from app.domain import events as E
from app.domain.states import (
    ACTIVE_ASSIGNMENT_STATUSES,
    DISPATCHABLE_ORDER_STATUSES,
    AssignmentStatus,
    OrderStatus,
    RiderStatus,
)
from app.domain.work import WorkLedger
from app.ports import EtaInput, GeoPoint


class Deferred(Exception):
    """Event arrived before the state it depends on; leave it pending and retry later."""


# ---------- audit / alerts ----------

def audit(session: Session, ctx, actor: str, action: str, entity_type: str, entity_id, detail: dict | None = None):
    session.add(AuditLog(at=ctx.clock.now(), actor=actor, action=action, entity_type=entity_type,
                         entity_id=str(entity_id), detail=detail or {}, trace_id=ctx.trace_id))


def raise_alert(session: Session, ctx, kind: str, message: str, *, severity: str = "warning",
                entity_type: str | None = None, entity_id=None, rider_id: str | None = None,
                dedupe_key: str | None = None) -> bool:
    """Insert an alert (deduplicated) and publish it. Returns True if new."""
    stmt = insert(Alert).values(
        kind=kind, severity=severity, message=message, entity_type=entity_type,
        entity_id=str(entity_id) if entity_id else None, rider_id=rider_id,
        dedupe_key=dedupe_key, created_at=ctx.clock.now(),
    )
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"])
    new_id = session.execute(stmt.returning(Alert.id)).scalar()
    if new_id is None:
        return False
    emit(session, ctx, E.ALERTS, "AlertRaised", entity_type="alert", entity_id=new_id, version=1,
         payload={"kind": kind, "severity": severity, "message": message},
         rider_id=rider_id, order_id=entity_id if entity_type == "order" else None)
    return True


# ---------- rider ledger ----------

def local_today(ctx) -> date:
    return ctx.clock.now().astimezone(ZoneInfo(ctx.settings.timezone)).date()


def ledger_of(r: Rider) -> WorkLedger:
    return WorkLedger(
        status=RiderStatus(r.status), shift_date=r.shift_date, shift_seconds=r.shift_seconds or 0.0,
        work_seconds=r.work_seconds or 0.0, segment_started_at=r.segment_started_at,
        break_required=bool(r.break_required),
    )


def apply_ledger(r: Rider, led: WorkLedger, ctx) -> None:
    r.status = led.status.value
    r.shift_date = led.shift_date
    r.shift_seconds = led.shift_seconds
    r.work_seconds = led.work_seconds
    r.segment_started_at = led.segment_started_at
    r.break_required = led.break_required
    r.version += 1
    r.updated_at = ctx.clock.now()


def set_rider_status(session: Session, ctx, r: Rider, target: RiderStatus, *, reason: str) -> None:
    from app.domain.states import rider_transition

    rider_transition(r.status, target)
    led = ledger_of(r).with_status(target, ctx.clock.now(), ctx.limits.required_break_s)
    apply_ledger(r, led, ctx)
    emit(session, ctx, E.ASSIGNMENTS, "RiderStatusChanged", entity_type="rider", entity_id=r.id,
         version=r.version, payload={"status": r.status, "reason": reason}, rider_id=r.id)


def rider_point(ctx, r: Rider) -> GeoPoint:
    """The rider's SAVED / last-known point (not GPS)."""
    return ctx.points.get(r.point_id) or GeoPoint(r.lat, r.lng)


def store_point(ctx, s: Store) -> GeoPoint:
    return ctx.points.get(s.id) or GeoPoint(s.lat, s.lng)


# ---------- orders ----------

def active_assignment(session: Session, order_id, *, lock: bool = False) -> Assignment | None:
    q = select(Assignment).where(
        Assignment.order_id == order_id, Assignment.status.in_([s.value for s in ACTIVE_ASSIGNMENT_STATUSES])
    )
    if lock:
        q = q.with_for_update()
    return session.execute(q).scalars().first()


def bump(order: Order, ctx) -> None:
    order.version += 1
    order.updated_at = ctx.clock.now()


def order_payload(o: Order) -> dict:
    return {
        "status": o.status,
        "eta_at": o.eta_at.isoformat() if o.eta_at else None,
        "eta_label": o.eta_label,
        "waiting_reason": o.dispatch_wait_reason,
    }


def emit_order(session: Session, ctx, o: Order, type_: str, extra: dict | None = None) -> None:
    payload = order_payload(o)
    if extra:
        payload.update(extra)
    # the rider holding this order must see its changes live (e.g. PACKED unlocks Collect)
    a = active_assignment(session, o.id)
    rider_id = a.rider_id if a is not None else (extra or {}).get("rider_id")
    emit(session, ctx, E.ORDERS, type_, entity_type="order", entity_id=o.id, version=o.version,
         payload=payload, order_id=o.id, store_id=o.store_id, customer_id=o.customer_id, rider_id=rider_id)


# ---------- road routing helpers (pure: stored BASE values + condition + clock, no network) ----------

def base_to_customer(o: Order, profile: str) -> float | None:
    return o.base_to_customer_dry_s if profile == "dry" else o.base_to_customer_rain_s


def dist_to_customer(o: Order, profile: str) -> float | None:
    return o.dist_to_customer_dry_m if profile == "dry" else o.dist_to_customer_rain_m


def base_to_store(a: Assignment, profile: str) -> float | None:
    return a.base_to_store_dry_s if profile == "dry" else a.base_to_store_rain_s


def dist_to_store(a: Assignment, profile: str) -> float | None:
    return a.dist_to_store_dry_m if profile == "dry" else a.dist_to_store_rain_m


def pick_remaining_s(ctx, o: Order, now) -> float:
    if o.status in (OrderStatus.PACKED, OrderStatus.PICKED_UP):
        return 0.0
    started = o.picking_started_at or o.created_at
    return max(0.0, ctx.settings.eta_pick_minutes * 60 - (now - started).total_seconds())


def plan_trip(ctx, o: Order, base_store_s: float | None, dist_store_m: float | None, state, now):
    """Full road trip for the Safety Guard: rider -> store (+ picking wait, overlap counted once)
    -> customer + handover, for the given condition. None = required data missing (fail closed)."""
    from datetime import timedelta

    from app.domain.safety_guard import TripPlan

    pl = ctx.planner
    profile = pl.profile(state)
    b_cust, d_cust = base_to_customer(o, profile), dist_to_customer(o, profile)
    if base_store_s is None or dist_store_m is None or b_cust is None or d_cust is None:
        return None
    to_store = pl.planned(base_store_s, state, now)
    wait = max(0.0, pick_remaining_s(ctx, o, now) - to_store)
    to_cust = pl.planned(b_cust, state, now + timedelta(seconds=to_store + wait))
    return TripPlan(distance_km=(dist_store_m + d_cust) / 1000, to_store_s=to_store, wait_at_store_s=wait,
                    to_customer_s=to_cust, handover_s=pl.handover_s(state), orders=1,
                    speed_cap_kmh=pl.speed_cap_kmh(state))


def refresh_eta(session: Session, ctx, o: Order, a: Assignment | None = None, state=None) -> None:
    """Recompute the ETA: max(remaining picking, rider arrival) + store->customer + handover, for the current
    travel condition. Never overwrites the first ETA. Records the condition, source and data version used."""
    from app.services.travel import current_condition

    now = ctx.clock.now()
    if o.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
        return
    state = state or current_condition(session)
    pl = ctx.planner
    profile = pl.profile(state)
    arrival = None
    collected_at = None
    travel_at = now
    if a is not None:
        if a.status == AssignmentStatus.ACCEPTED and a.accepted_at:
            planned_store = pl.planned(base_to_store(a, profile), state, a.accepted_at)
            arrival = None if planned_store is None else planned_store - (now - a.accepted_at).total_seconds()
        elif a.status == AssignmentStatus.AT_STORE:
            arrival = 0.0
        elif a.status == AssignmentStatus.COLLECTED:
            collected_at = travel_at = a.collected_at
    travel = pl.planned(base_to_customer(o, profile), state, travel_at)
    handover = pl.handover_s(state)
    res = ctx.eta.estimate(EtaInput(
        now=now, order_created_at=o.created_at, picking_started_at=o.picking_started_at,
        packed=o.status in (OrderStatus.PACKED, OrderStatus.PICKED_UP), rider_arrival_s=arrival,
        travel_to_customer_s=travel, collected_at=collected_at, handover_s=handover,
    ))
    o.eta_at, o.eta_label = res.eta_at, res.label
    prov = (o.routing_info or {}).get(profile, {})
    o.eta_info = {
        "condition": state.condition, "condition_version": state.version, "closure_version": state.closure_version,
        "profile": profile, "source": prov.get("source"), "data_version": prov.get("data_version"),
        "factor": round(pl.factor(state, travel_at), 4), "planned_travel_s": travel, "handover_s": handover,
        "computed_at": now.isoformat(),
    }
    if o.first_eta_at is None and res.eta_at is not None:
        o.first_eta_at, o.first_eta_label = res.eta_at, res.label
        o.first_eta_info = dict(o.eta_info)


def request_dispatch(session: Session, ctx, o: Order, reason: str) -> None:
    o.dispatch_requested_at = ctx.clock.now()
    emit(session, ctx, E.DISPATCH, "DispatchRequested", entity_type="order", entity_id=o.id, version=o.version,
         payload={"reason": reason}, order_id=o.id, store_id=o.store_id, customer_id=o.customer_id)


def request_dispatch_for_waiting(session: Session, ctx, reason: str, limit: int = 10) -> int:
    """A rider became available: publish dispatch requests for the longest-waiting orders."""
    waiting = session.execute(
        select(Order).where(
            Order.dispatch_waiting_since.is_not(None),
            Order.status.in_([s.value for s in DISPATCHABLE_ORDER_STATUSES]),
        ).order_by(Order.dispatch_waiting_since).limit(limit)
    ).scalars().all()
    for o in waiting:
        request_dispatch(session, ctx, o, reason)
    return len(waiting)
