"""Baseline dispatch: offer the order to the longest-idle eligible rider that passes the Safety Guard."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Assignment, Order, Rider, Store
from app.adapters.routing.router import RoutingUnavailable
from app.domain import events as E
from app.domain import safety_guard
from app.domain.safety_guard import TripPlan
from app.domain.states import DISPATCHABLE_ORDER_STATUSES, AssignmentStatus, OrderStatus, RiderStatus
from app.logging import get_logger
from app.ports import GeoPoint, RiderCandidate
from app.services.common import (
    Deferred,
    active_assignment,
    audit,
    bump,
    emit_order,
    ledger_of,
    raise_alert,
    rider_point,
    set_rider_status,
    store_point,
)

log = get_logger("dispatch")

EXCLUDED_AFTER = (AssignmentStatus.DECLINED.value, AssignmentStatus.EXPIRED.value, AssignmentStatus.CANCELLED.value)


def _mark_waiting(session: Session, ctx, o: Order, reason: str, detail: dict | None = None) -> str:
    changed = o.dispatch_waiting_since is None or o.dispatch_wait_reason != reason
    if o.dispatch_waiting_since is None:
        o.dispatch_waiting_since = ctx.clock.now()
    o.dispatch_wait_reason = reason
    if changed:
        bump(o, ctx)
        emit_order(session, ctx, o, "OrderDispatchWaiting", {"reason": reason, **(detail or {})})
    return f"waiting:{reason}"


def pick_wait_s(ctx, o: Order, travel_to_store_s: float) -> float:
    if o.status == OrderStatus.PACKED:
        return 0.0
    started = o.picking_started_at or o.created_at
    remaining = max(0.0, ctx.settings.eta_pick_minutes * 60 - (ctx.clock.now() - started).total_seconds())
    return max(0.0, remaining - travel_to_store_s)


def dispatch_order(session: Session, ctx, order_id) -> str:
    """Handle one DispatchRequested. Safe to repeat: re-reads current state under lock."""
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None:
        raise Deferred(f"order {order_id} not visible yet")
    if o.status not in DISPATCHABLE_ORDER_STATUSES:
        return "not_dispatchable"
    if active_assignment(session, o.id) is not None:
        return "already_assigned"

    excluded = set(session.execute(
        select(Assignment.rider_id).where(Assignment.order_id == o.id, Assignment.status.in_(EXCLUDED_AFTER))
    ).scalars())
    q = select(Rider).where(Rider.status == RiderStatus.IDLE.value)
    if excluded:
        q = q.where(Rider.id.not_in(excluded))
    # read candidates WITHOUT locking; lock one at a time below so parallel dispatches do not
    # starve each other (a rider locked by another dispatch is skipped, not waited for)
    candidates = session.execute(q.order_by(Rider.idle_since, Rider.id)).scalars().all()
    ranked = ctx.policy.rank(RiderCandidate(r.id, r.idle_since, rider_point(r)) for r in candidates)

    if not ranked:
        idle_excluded = session.execute(
            select(Rider.id).where(Rider.status == RiderStatus.IDLE.value, Rider.id.in_(list(excluded) or [""]))
        ).scalars().all()
        reason = "ONLY_DECLINED_RIDERS_IDLE" if idle_excluded else "NO_IDLE_RIDER"
        return _mark_waiting(session, ctx, o, reason)

    store = session.get(Store, o.store_id)
    dest = GeoPoint(o.delivery_lat, o.delivery_lng)
    try:
        to_customer = ctx.router.route(store_point(store), dest)
    except RoutingUnavailable:
        return _hold_for_routing(session, ctx, o)

    blocked: dict[str, list[str]] = {}
    skipped = 0
    now = ctx.clock.now()
    for cand in ranked:
        r = session.execute(
            select(Rider).where(Rider.id == cand.rider_id, Rider.status == RiderStatus.IDLE.value)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True)
        ).scalars().first()
        if r is None:  # taken by a concurrent dispatch or changed state
            skipped += 1
            continue
        try:
            to_store = ctx.router.route(rider_point(r), store_point(store))
        except RoutingUnavailable:
            return _hold_for_routing(session, ctx, o)
        trip = TripPlan(
            distance_km=to_store.distance_km + to_customer.distance_km,
            to_store_s=to_store.duration_s,
            wait_at_store_s=pick_wait_s(ctx, o, to_store.duration_s),
            to_customer_s=to_customer.duration_s,
            handover_s=ctx.settings.eta_handover_minutes * 60,
            orders=1,
        )
        decision = safety_guard.check(ctx.limits, ledger_of(r), trip, now, phase="offer")
        if not decision.allowed:
            blocked[r.id] = list(decision.reasons)
            continue
        a = Assignment(
            order_id=o.id, rider_id=r.id, status=AssignmentStatus.OFFERED.value, policy=ctx.policy.name,
            plan_distance_km=trip.distance_km, plan_to_store_s=trip.to_store_s, plan_wait_s=trip.wait_at_store_s,
            plan_to_customer_s=trip.to_customer_s, plan_handover_s=trip.handover_s,
            plan_cautious_s=decision.cautious_trip_s, route_label=to_store.label,
            offered_at=now, expires_at=now + timedelta(seconds=ctx.settings.offer_timeout_seconds),
        )
        session.add(a)
        session.flush()  # partial unique indexes reject any double booking here
        set_rider_status(session, ctx, r, RiderStatus.BUSY, reason="offer")
        o.dispatch_waiting_since, o.dispatch_wait_reason = None, None
        bump(o, ctx)
        emit(session, ctx, E.ASSIGNMENTS, "AssignmentOffered", entity_type="assignment", entity_id=a.id,
             version=a.version, payload={"status": a.status, "expires_at": a.expires_at.isoformat()},
             order_id=o.id, rider_id=r.id, store_id=o.store_id, customer_id=o.customer_id)
        emit_order(session, ctx, o, "OrderRiderOffered", {"rider_id": r.id})
        audit(session, ctx, "dispatch", "assignment.offer", "assignment", a.id,
              {"order_id": str(o.id), "rider_id": r.id, "blocked": blocked})
        return "offered"

    if not blocked:
        return _mark_waiting(session, ctx, o, "NO_IDLE_RIDER")
    return _mark_waiting(session, ctx, o, "ALL_RIDERS_BLOCKED_BY_SAFETY", {"blocked": blocked, "skipped": skipped})


def _hold_for_routing(session, ctx, o: Order) -> str:
    raise_alert(session, ctx, "assignment_held_routing",
                f"Assignment held for order {str(o.id)[:8]}: routing unavailable and no cached route.",
                severity="critical", entity_type="order", entity_id=o.id,
                dedupe_key=f"assignment_held_routing:{o.id}")
    return _mark_waiting(session, ctx, o, "ROUTING_UNAVAILABLE")
