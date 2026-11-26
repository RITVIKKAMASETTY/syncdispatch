"""Shared helpers for services: alerts, audit, rider ledger, ETA refresh, dispatch triggers."""
from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Alert, Assignment, AuditLog, Order, Rider, Store
from app.adapters.routing.router import RoutingUnavailable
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


def rider_point(r: Rider) -> GeoPoint:
    return GeoPoint(r.lat, r.lng)


def store_point(s: Store) -> GeoPoint:
    return GeoPoint(s.lat, s.lng)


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


def refresh_eta(session: Session, ctx, o: Order, a: Assignment | None = None) -> None:
    """Recompute the order ETA after a state change. Never changes first_eta_at once set."""
    now = ctx.clock.now()
    if o.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
        return
    if o.route_to_customer_s is None:
        store = session.get(Store, o.store_id)
        try:
            r = ctx.router.route(store_point(store), GeoPoint(o.delivery_lat, o.delivery_lng))
            o.route_to_customer_s, o.route_to_customer_km = r.duration_s, r.distance_km
        except RoutingUnavailable:
            pass
    arrival = None
    collected_at = None
    if a is not None:
        if a.status == AssignmentStatus.ACCEPTED and a.accepted_at:
            arrival = a.plan_to_store_s - (now - a.accepted_at).total_seconds()
        elif a.status == AssignmentStatus.AT_STORE:
            arrival = 0.0
        elif a.status == AssignmentStatus.COLLECTED:
            collected_at = a.collected_at
    res = ctx.eta.estimate(EtaInput(
        now=now, order_created_at=o.created_at, picking_started_at=o.picking_started_at,
        packed=o.status in (OrderStatus.PACKED, OrderStatus.PICKED_UP), rider_arrival_s=arrival,
        travel_to_customer_s=o.route_to_customer_s, collected_at=collected_at,
    ))
    o.eta_at, o.eta_label = res.eta_at, res.label
    if o.first_eta_at is None and res.eta_at is not None:
        o.first_eta_at, o.first_eta_label = res.eta_at, res.label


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
