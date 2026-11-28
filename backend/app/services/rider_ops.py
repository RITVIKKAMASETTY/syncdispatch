"""Rider actions: duty, breaks, accept/decline, arrive, collect, deliver, offer expiry."""
from __future__ import annotations

import uuid
from datetime import timedelta
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.ledgers import SqlStockLedger
from app.domain.flow import StoreOption, nearest_store
from app.ports import GeoPoint, RoadLeg
from app.adapters.db.models import Assignment, Inventory, Order, Reservation, Rider
from app.domain import events as E
from app.domain import safety_guard
from app.domain.errors import Conflict, NotFound, SafetyBlocked
from app.domain.states import (
    AssignmentStatus,
    OrderStatus,
    RiderStatus,
    assignment_transition,
    can_collect,
    order_transition,
)
from app.services.common import (
    audit,
    base_to_store,
    dist_to_store,
    plan_trip,
    bump,
    emit_order,
    ledger_of,
    local_today,
    refresh_eta,
    request_dispatch,
    request_dispatch_for_waiting,
    set_rider_status,
)
from app.services.travel import current_condition


def _rider(session: Session, rider_id: str) -> Rider:
    r = session.get(Rider, rider_id, with_for_update=True)
    if r is None:
        raise NotFound("Unknown rider.")
    return r


def _active_for_rider(session: Session, rider_id: str) -> Assignment | None:
    return session.execute(
        select(Assignment).where(
            Assignment.rider_id == rider_id,
            Assignment.status.in_([s.value for s in
                                   (AssignmentStatus.OFFERED, AssignmentStatus.ACCEPTED,
                                    AssignmentStatus.AT_STORE, AssignmentStatus.COLLECTED)]),
        )
    ).scalars().first()


# ---------------- duty and breaks ----------------

def go_on_duty(session: Session, ctx, rider_id: str) -> Rider:
    r = _rider(session, rider_id)
    if r.status != RiderStatus.OFF_DUTY:
        raise Conflict("You are already on duty.", code="ALREADY_ON_DUTY")
    led = ledger_of(r).start_new_day_if_needed(local_today(ctx))
    if safety_guard.shift_exhausted(ctx.limits, led, ctx.clock.now()):
        raise SafetyBlocked("Today's shift limit is reached. Rest and come back tomorrow.", code="SHIFT_LIMIT")
    r.shift_date, r.shift_seconds, r.work_seconds, r.break_required = (
        led.shift_date, led.shift_seconds, led.work_seconds, led.break_required)
    set_rider_status(session, ctx, r, RiderStatus.IDLE, reason="on_duty")
    r.idle_since = ctx.clock.now()
    request_dispatch_for_waiting(session, ctx, "rider_on_duty")
    audit(session, ctx, f"rider:{rider_id}", "rider.on_duty", "rider", rider_id)
    return r


def go_off_duty(session: Session, ctx, rider_id: str) -> Rider:
    r = _rider(session, rider_id)
    if r.status == RiderStatus.RETURNING:
        raise Conflict("Finish riding back to the store first.", code="RETURNING")
    if _active_for_rider(session, rider_id) is not None or r.status == RiderStatus.BUSY:
        raise Conflict("Finish your task first (you may decline an offer you have not accepted).",
                       code="HAS_ACTIVE_ASSIGNMENT")
    if r.status == RiderStatus.OFF_DUTY:
        raise Conflict("You are already off duty.", code="ALREADY_OFF_DUTY")
    set_rider_status(session, ctx, r, RiderStatus.OFF_DUTY, reason="off_duty")
    r.idle_since = None
    audit(session, ctx, f"rider:{rider_id}", "rider.off_duty", "rider", rider_id)
    return r


def start_break(session: Session, ctx, rider_id: str) -> Rider:
    r = _rider(session, rider_id)
    if _active_for_rider(session, rider_id) is not None or r.status == RiderStatus.BUSY:
        raise Conflict("Finish your task first (you may decline an offer you have not accepted).",
                       code="HAS_ACTIVE_ASSIGNMENT")
    if r.status != RiderStatus.IDLE:
        raise Conflict("You can start a break only while on duty and free.", code="NOT_IDLE")
    required = safety_guard.needs_break(ctx.limits, ledger_of(r), ctx.clock.now())
    set_rider_status(session, ctx, r, RiderStatus.ON_BREAK, reason="break_start")
    r.break_required = required
    r.idle_since = None
    audit(session, ctx, f"rider:{rider_id}", "rider.break_start", "rider", rider_id, {"required": required})
    return r


def end_break(session: Session, ctx, rider_id: str, *, by: str = "rider") -> Rider:
    r = _rider(session, rider_id)
    if r.status != RiderStatus.ON_BREAK:
        raise Conflict("You are not on a break.", code="NOT_ON_BREAK")
    led = ledger_of(r)
    elapsed = led.break_elapsed_seconds(ctx.clock.now())
    if r.break_required and elapsed < ctx.limits.required_break_s:
        mins = int((ctx.limits.required_break_s - elapsed + 59) // 60)
        raise SafetyBlocked(f"This break is required. {mins} min left.", code="BREAK_REQUIRED",
                            details={"remaining_s": ctx.limits.required_break_s - elapsed})
    set_rider_status(session, ctx, r, RiderStatus.IDLE, reason=f"break_end:{by}")
    r.break_required = False
    r.idle_since = ctx.clock.now()
    request_dispatch_for_waiting(session, ctx, "rider_break_ended")
    audit(session, ctx, f"{by}:{rider_id}", "rider.break_end", "rider", rider_id, {"elapsed_s": elapsed})
    return r


# ---------------- assignments ----------------

def _load(session: Session, rider_id: str, assignment_id) -> tuple[Order, Assignment, Rider]:
    aid = uuid.UUID(str(assignment_id))
    peek = session.get(Assignment, aid)
    if peek is None or peek.rider_id != rider_id:
        raise NotFound("Task not found.")
    # lock order -> assignment -> rider (same order everywhere to avoid deadlocks)
    o = session.get(Order, peek.order_id, with_for_update=True)
    a = session.get(Assignment, aid, with_for_update=True, populate_existing=True)
    r = _rider(session, rider_id)
    return o, a, r


def _peers(session: Session, a: Assignment) -> list[tuple[Order, Assignment]]:
    """Step 4: the OTHER active assignments of the same trip (locked: order, then assignment)."""
    if a.trip_id is None:
        return []
    rows = session.execute(select(Assignment).where(Assignment.trip_id == a.trip_id, Assignment.id != a.id,
                                                    Assignment.status.in_([s.value for s in (
                                                        AssignmentStatus.OFFERED, AssignmentStatus.ACCEPTED,
                                                        AssignmentStatus.AT_STORE, AssignmentStatus.COLLECTED)]))
                           .order_by(Assignment.order_id)).scalars().all()
    out = []
    for x in rows:
        o = session.get(Order, x.order_id, with_for_update=True)
        out.append((o, session.get(Assignment, x.id, with_for_update=True, populate_existing=True)))
    return out


def _trip_plan(session: Session, a: Assignment):
    from app.adapters.db.models import Trip
    from app.domain.safety_guard import TripPlan
    t = session.get(Trip, a.trip_id) if a.trip_id else None
    if t is None or not t.plan:
        return None
    f = {k: t.plan[k] for k in ("distance_km", "to_store_s", "wait_at_store_s", "to_customer_s", "handover_s",
                                "orders", "speed_cap_kmh", "return_s", "return_km") if k in t.plan}
    return TripPlan(**f)


def _emit_assignment(session, ctx, a: Assignment, o: Order, type_: str, extra: dict | None = None):
    emit(session, ctx, E.ASSIGNMENTS, type_, entity_type="assignment", entity_id=a.id, version=a.version,
         payload={"status": a.status, **(extra or {})}, order_id=o.id, rider_id=a.rider_id,
         store_id=o.store_id, customer_id=o.customer_id)


def _set_assignment(a: Assignment, target: AssignmentStatus, ctx) -> None:
    assignment_transition(a.status, target)
    a.status = target.value
    a.version += 1
    if target in (AssignmentStatus.DECLINED, AssignmentStatus.EXPIRED, AssignmentStatus.CANCELLED,
                  AssignmentStatus.COMPLETED):
        a.ended_at = ctx.clock.now()


def _release_rider(session, ctx, r: Rider, reason: str, *, reset_idle: bool) -> None:
    """Rider goes back to IDLE. Decline/expiry keep the original idle time (no penalty)."""
    if r.status == RiderStatus.BUSY:
        set_rider_status(session, ctx, r, RiderStatus.IDLE, reason=reason)
        if reset_idle or r.idle_since is None:
            r.idle_since = ctx.clock.now()


@dataclass
class AcceptResult:
    assignment: Assignment
    accepted: bool
    reasons: list[str]


def accept(session: Session, ctx, rider_id: str, assignment_id) -> AcceptResult:
    o, a, r = _load(session, rider_id, assignment_id)
    if a.status != AssignmentStatus.OFFERED:
        raise Conflict(f"This offer is {a.status.lower()}.", code="OFFER_NOT_OPEN")
    now = ctx.clock.now()
    if a.expires_at <= now:
        raise Conflict("This offer has expired.", code="OFFER_EXPIRED")
    if a.trip_id is not None:
        return _accept_trip(session, ctx, rider_id, o, a, r, now)
    # re-plan the full road trip with the CURRENT travel condition from stored base values (no network call)
    state = current_condition(session, lock=True)
    profile = ctx.planner.profile(state)
    ret = None
    if ctx.settings.rider_return_to_store:  # the same full trip as the offer: including the ride back to a store
        leg = ((a.routing_info or {}).get("return_legs") or {}).get(profile)
        ret = (leg[0], leg[1]) if leg else None
    trip = plan_trip(ctx, o, base_to_store(a, profile), dist_to_store(a, profile), state, now, return_leg=ret)
    decision = safety_guard.check(ctx.limits, ledger_of(r), trip, now, phase="accept", available_until=r.shift_end_at)
    if not decision.allowed:
        _set_assignment(a, AssignmentStatus.CANCELLED, ctx)
        a.end_reason = "safety_guard_on_accept:" + ",".join(decision.reasons)
        _release_rider(session, ctx, r, "safety_guard_on_accept", reset_idle=False)
        _emit_assignment(session, ctx, a, o, "AssignmentCancelled", {"reasons": list(decision.reasons)})
        request_dispatch(session, ctx, o, "safety_guard_on_accept")
        audit(session, ctx, f"rider:{rider_id}", "assignment.accept_blocked", "assignment", a.id,
              {"reasons": list(decision.reasons)})
        return AcceptResult(a, False, list(decision.reasons))
    _set_assignment(a, AssignmentStatus.ACCEPTED, ctx)
    a.accepted_at = now
    a.plan_to_store_s, a.plan_wait_s, a.plan_to_customer_s = trip.to_store_s, trip.wait_at_store_s, trip.to_customer_s
    a.plan_handover_s, a.plan_cautious_s, a.plan_distance_km = trip.handover_s, decision.cautious_trip_s, trip.distance_km
    a.condition, a.condition_version = state.condition, state.version
    o.rider_assigned_at = now
    bump(o, ctx)
    refresh_eta(session, ctx, o, a, state=state)
    _emit_assignment(session, ctx, a, o, "AssignmentAccepted")
    emit_order(session, ctx, o, "OrderRiderAssigned", {"rider_id": rider_id, "rider_name": r.name})
    audit(session, ctx, f"rider:{rider_id}", "assignment.accept", "assignment", a.id)
    return AcceptResult(a, True, [])


def _accept_trip(session: Session, ctx, rider_id: str, o: Order, a: Assignment, r: Rider, now) -> AcceptResult:
    """Step 4: accepting one order of a batch accepts the whole trip; the Safety Guard re-checks the FULL trip
    (both drops, handovers, return, scheduled shift end) with the rider's current work and shift time."""
    group = [(o, a)] + _peers(session, a)
    plan = _trip_plan(session, a)
    decision = safety_guard.check(ctx.limits, ledger_of(r), plan, now, phase="accept", available_until=r.shift_end_at)
    if not decision.allowed:
        for oo, aa in group:
            _set_assignment(aa, AssignmentStatus.CANCELLED, ctx)
            aa.end_reason = "safety_guard_on_accept:" + ",".join(decision.reasons)
            _emit_assignment(session, ctx, aa, oo, "AssignmentCancelled", {"reasons": list(decision.reasons)})
            request_dispatch(session, ctx, oo, "safety_guard_on_accept")
        _end_trip(session, ctx, a)
        _release_rider(session, ctx, r, "safety_guard_on_accept", reset_idle=False)
        return AcceptResult(a, False, list(decision.reasons))
    state = current_condition(session, lock=True)
    for oo, aa in group:
        if aa.status != AssignmentStatus.OFFERED:
            continue
        _set_assignment(aa, AssignmentStatus.ACCEPTED, ctx)
        aa.accepted_at = now
        aa.plan_cautious_s = decision.cautious_trip_s
        oo.rider_assigned_at = now
        bump(oo, ctx)
        refresh_eta(session, ctx, oo, aa, state=state)
        _emit_assignment(session, ctx, aa, oo, "AssignmentAccepted", {"trip_id": str(a.trip_id)})
        emit_order(session, ctx, oo, "OrderRiderAssigned", {"rider_id": rider_id, "rider_name": r.name})
    audit(session, ctx, f"rider:{rider_id}", "trip.accept", "trip", a.trip_id, {"orders": [str(x.id) for x, _ in group]})
    return AcceptResult(a, True, [])


def _end_trip(session: Session, ctx, a: Assignment) -> None:
    if a.trip_id is not None:
        from app.adapters.db.ledgers import end_trip_if_done
        end_trip_if_done(session, a.trip_id, ctx.clock.now())


def decline(session: Session, ctx, rider_id: str, assignment_id) -> Assignment:
    o, a, r = _load(session, rider_id, assignment_id)
    if a.status != AssignmentStatus.OFFERED:
        raise Conflict("Only an offer you have not accepted can be declined.", code="OFFER_NOT_OPEN")
    for oo, aa in _peers(session, a):  # declining a batch declines the whole trip (no penalty)
        _set_assignment(aa, AssignmentStatus.DECLINED, ctx)
        aa.end_reason = "declined"
        _emit_assignment(session, ctx, aa, oo, "AssignmentDeclined")
        request_dispatch(session, ctx, oo, "declined")
    _set_assignment(a, AssignmentStatus.DECLINED, ctx)
    a.end_reason = "declined"
    _end_trip(session, ctx, a)
    _release_rider(session, ctx, r, "declined", reset_idle=False)
    _emit_assignment(session, ctx, a, o, "AssignmentDeclined")
    request_dispatch(session, ctx, o, "declined")
    request_dispatch_for_waiting(session, ctx, "rider_free")
    audit(session, ctx, f"rider:{rider_id}", "assignment.decline", "assignment", a.id)
    return a


def arrive(session: Session, ctx, rider_id: str, assignment_id) -> Assignment:
    o, a, r = _load(session, rider_id, assignment_id)
    for oo, aa in _peers(session, a):  # one arrival for the whole trip
        if aa.status == AssignmentStatus.ACCEPTED:
            _set_assignment(aa, AssignmentStatus.AT_STORE, ctx)
            aa.at_store_at = ctx.clock.now()
            bump(oo, ctx)
            refresh_eta(session, ctx, oo, aa)
            _emit_assignment(session, ctx, aa, oo, "AssignmentAtStore")
            emit_order(session, ctx, oo, "OrderRiderAtStore", {"rider_id": rider_id})
    _set_assignment(a, AssignmentStatus.AT_STORE, ctx)
    a.at_store_at = ctx.clock.now()
    bump(o, ctx)
    refresh_eta(session, ctx, o, a)
    _emit_assignment(session, ctx, a, o, "AssignmentAtStore")
    emit_order(session, ctx, o, "OrderRiderAtStore", {"rider_id": rider_id})
    audit(session, ctx, f"rider:{rider_id}", "assignment.arrive", "assignment", a.id)
    return a


def collect(session: Session, ctx, rider_id: str, assignment_id) -> Assignment:
    o, a, r = _load(session, rider_id, assignment_id)
    ok, why = can_collect(o.status, a.status)
    if not ok:
        raise Conflict(why, code="CANNOT_COLLECT")
    peers = _peers(session, a)
    if peers:  # a batch is collected together: every bag must be packed first
        for oo, aa in peers:
            pok, pwhy = can_collect(oo.status, aa.status)
            if not pok:
                raise Conflict("Both bags of this batch must be packed before collection. " + pwhy,
                               code="BATCH_NOT_READY")
        for oo, aa in peers:
            _collect_one(session, ctx, rider_id, oo, aa)
    return _collect_one(session, ctx, rider_id, o, a)


def _collect_one(session: Session, ctx, rider_id: str, o: Order, a: Assignment) -> Assignment:
    order_transition(o.status, OrderStatus.PICKED_UP)
    _set_assignment(a, AssignmentStatus.COLLECTED, ctx)
    now = ctx.clock.now()
    a.collected_at = now
    o.status, o.picked_up_at = OrderStatus.PICKED_UP.value, now
    # stock leaves the store: on_hand and reserved go down together (shared StockLedger contract)
    lines = SqlStockLedger(session, ctx.clock).consume(o.id)
    bump(o, ctx)
    refresh_eta(session, ctx, o, a)
    _emit_assignment(session, ctx, a, o, "AssignmentCollected")
    emit_order(session, ctx, o, "OrderStatusChanged")
    emit(session, ctx, E.INVENTORY, "StockConsumed", entity_type="store_inventory", entity_id=o.store_id,
         version=o.version, payload={"lines": lines, "order_id": str(o.id)}, order_id=o.id, store_id=o.store_id)
    audit(session, ctx, f"rider:{rider_id}", "assignment.collect", "assignment", a.id)
    return a


def deliver(session: Session, ctx, rider_id: str, assignment_id) -> Assignment:
    o, a, r = _load(session, rider_id, assignment_id)
    if a.status != AssignmentStatus.COLLECTED:
        raise Conflict("Collect the order before marking it delivered.", code="NOT_COLLECTED")
    order_transition(o.status, OrderStatus.DELIVERED)
    _set_assignment(a, AssignmentStatus.COMPLETED, ctx)
    now = ctx.clock.now()
    a.completed_at = now
    a.end_reason = "completed"
    o.status, o.delivered_at = OrderStatus.DELIVERED.value, now
    bump(o, ctx)
    more = [x for x in _peers(session, a) if x[1].status == AssignmentStatus.COLLECTED]
    # The rider's saved point becomes the delivery point (no invented movement).
    dest = ctx.points.get(o.delivery_point_id) if o.delivery_point_id else None
    if dest is not None:
        r.point_id, r.lat, r.lng = dest.point_id, dest.lat, dest.lng
    else:
        r.point_id, r.lat, r.lng = None, o.delivery_lat, o.delivery_lng
    if more:
        pass  # Step 4 batch: the next drop follows; the rider stays on this trip (no return yet)
    elif ctx.settings.rider_return_to_store:
        # Step 3 baseline: ride back to the nearest store by road; eligible again only on arrival there
        target = _nearest_store_by_road(session, ctx, dest or GeoPoint(o.delivery_lat, o.delivery_lng))
        set_rider_status(session, ctx, r, RiderStatus.RETURNING, reason="returning_to_store")
        r.return_store_id = target.store_id if target else o.store_id
        planned = ctx.planner.planned(target.planned_s, current_condition(session), now) if target else None
        r.return_eta_at = now + timedelta(seconds=planned) if planned is not None else now
    else:
        _release_rider(session, ctx, r, "delivered", reset_idle=True)
    _emit_assignment(session, ctx, a, o, "AssignmentCompleted")
    emit_order(session, ctx, o, "OrderStatusChanged")
    _end_trip(session, ctx, a)
    if not more:
        request_dispatch_for_waiting(session, ctx, "rider_free")
    audit(session, ctx, f"rider:{rider_id}", "assignment.deliver", "assignment", a.id)
    return a


def _nearest_store_by_road(session: Session, ctx, frm: GeoPoint):
    """Shared rule (domain.flow.nearest_store) on BASE road times for the current condition's profile.
    Uses matrix/cache first when available; this runs inside the deliver transaction, so a live OSRM call
    here would be a network call under lock - the matrix makes it a local lookup."""
    from app.adapters.db.models import Store
    stores = session.execute(select(Store).order_by(Store.id)).scalars().all()
    state = current_condition(session)
    profile = ctx.planner.profile(state)
    pts = [ctx.points.get(s.id) or GeoPoint(s.lat, s.lng) for s in stores]
    m = ctx.routing.matrix
    cells = (m.table(profile, [frm], pts)[0] if m is not None and m.covers([frm, *pts]) else
             ctx.routing.table(profile, [frm], pts)[0])
    opts = [StoreOption(s.id, c.duration_s, c.distance_m) for s, c in zip(stores, cells) if isinstance(c, RoadLeg)]
    return nearest_store(opts)


def return_arrived(session: Session, ctx, rider_id: str, *, by: str = "rider") -> Rider:
    """A returning rider reached the store: IDLE there (saved point = that store), eligible for offers."""
    r = _rider(session, rider_id)
    if r.status != RiderStatus.RETURNING:
        raise Conflict("You are not returning to a store.", code="NOT_RETURNING")
    store_id = r.return_store_id
    pt = ctx.points.get(store_id) if store_id else None
    if pt is not None:
        r.point_id, r.lat, r.lng = pt.point_id, pt.lat, pt.lng
    set_rider_status(session, ctx, r, RiderStatus.IDLE, reason=f"arrived_at_store:{by}")
    r.idle_since = ctx.clock.now()
    r.return_store_id, r.return_eta_at = None, None
    request_dispatch_for_waiting(session, ctx, "rider_back_at_store")
    audit(session, ctx, f"{by}:{rider_id}", "rider.return_arrived", "rider", rider_id, {"store_id": store_id})
    return r


def expire_offer(session: Session, ctx, assignment_id) -> bool:
    peek = session.get(Assignment, uuid.UUID(str(assignment_id)))
    if peek is None:
        return False
    o, a, r = _load(session, peek.rider_id, assignment_id)
    if a.status != AssignmentStatus.OFFERED or a.expires_at > ctx.clock.now():
        return False
    for oo, aa in _peers(session, a):
        if aa.status == AssignmentStatus.OFFERED:
            _set_assignment(aa, AssignmentStatus.EXPIRED, ctx)
            aa.end_reason = "expired"
            _emit_assignment(session, ctx, aa, oo, "AssignmentExpired")
            request_dispatch(session, ctx, oo, "offer_expired")
    _set_assignment(a, AssignmentStatus.EXPIRED, ctx)
    a.end_reason = "expired"
    _end_trip(session, ctx, a)
    _release_rider(session, ctx, r, "offer_expired", reset_idle=False)
    _emit_assignment(session, ctx, a, o, "AssignmentExpired")
    request_dispatch(session, ctx, o, "offer_expired")
    audit(session, ctx, "scheduler", "assignment.expire", "assignment", a.id)
    return True
