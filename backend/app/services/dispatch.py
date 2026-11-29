"""Baseline dispatch: offer the order to the longest-idle eligible rider that passes the Safety Guard.

Two phases so that no database lock is held during a network call:
  prepare()        - read a snapshot (order, idle riders, travel condition) and fetch BASE road legs for every
                     candidate in ONE table call per profile (rider points -> store, store -> customer).
  dispatch_order() - in a transaction: lock the order, recheck its version and the travel condition; lock riders
                     one at a time (SKIP LOCKED), recheck each rider's version and state, run the Safety Guard on
                     the full road trip, and commit the offer. A changed snapshot raises StaleSnapshot -> re-prepare.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Assignment, Order, Rider, Store
from app.domain import events as E
from app.adapters.db.ledgers import SqlAssignmentBook
from app.domain.flow import Evaluation, Skip, StoreOption, nearest_store, select_rider
from app.domain.states import DISPATCHABLE_ORDER_STATUSES, AssignmentStatus, RiderStatus
from app.logging import get_logger
from app.ports import GeoPoint, RiderCandidate
from app.services.common import (
    Deferred,
    active_assignment,
    audit,
    bump,
    emit_order,
    ledger_of,
    pick_remaining_s,
    plan_trip,
    raise_alert,
    rider_point,
    set_rider_status,
    store_point,
)
from app.services.travel import BaseLegs, ConditionState, current_condition, leg_m, leg_s, provenance

log = get_logger("dispatch")

EXCLUDED_AFTER = (AssignmentStatus.DECLINED.value, AssignmentStatus.EXPIRED.value, AssignmentStatus.CANCELLED.value)


class StaleSnapshot(Exception):
    """Order, rider set or travel condition changed after routing; prepare again."""


@dataclass
class DispatchPrep:
    order_id: uuid.UUID
    order_version: int
    state: ConditionState | None
    candidates: list[RiderCandidate] = field(default_factory=list)
    rider_versions: dict[str, int] = field(default_factory=dict)
    to_store: dict[str, BaseLegs] = field(default_factory=dict)  # rider_id -> base legs rider point -> store
    to_customer: BaseLegs | None = None  # store -> customer
    skip: str | None = None  # reason to stop early (not dispatchable, already assigned)
    excluded_idle: int = 0
    return_legs: list[BaseLegs] | None = None  # customer -> each store (Step 3 return-to-store)
    return_store_ids: list[str] = field(default_factory=list)  # store ids, same order as return_legs
    store_pt: GeoPoint | None = None  # Step 6: for the closure proof
    dest: GeoPoint | None = None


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
    return max(0.0, pick_remaining_s(ctx, o, ctx.clock.now()) - travel_to_store_s)


def prepare(ctx, order_id) -> DispatchPrep:
    oid = uuid.UUID(str(order_id))
    with ctx.session_factory() as s:
        o = s.get(Order, oid)
        if o is None:
            raise Deferred(f"order {order_id} not visible yet")
        prep = DispatchPrep(oid, o.version, current_condition(s))
        if o.status not in DISPATCHABLE_ORDER_STATUSES:
            prep.skip = "not_dispatchable"
            return prep
        if active_assignment(s, o.id) is not None:
            prep.skip = "already_assigned"
            return prep
        excluded = set(s.execute(select(Assignment.rider_id).where(
            Assignment.order_id == o.id, Assignment.status.in_(EXCLUDED_AFTER))).scalars())
        idle = s.execute(select(Rider).where(Rider.status == RiderStatus.IDLE.value)
                         .order_by(Rider.idle_since, Rider.id)).scalars().all()
        now0 = ctx.clock.now()
        # Step 6: a stopped or paused rider gets no new work (no penalty for pausing)
        idle = [r for r in idle if r.stopped_at is None and (r.paused_until is None or r.paused_until <= now0)]
        riders = [r for r in idle if r.id not in excluded]
        prep.excluded_idle = len(idle) - len(riders)
        store_pt = store_point(ctx, s.get(Store, o.store_id))
        all_stores = s.execute(select(Store).order_by(Store.id)).scalars().all()
        all_store_pts = [store_point(ctx, x) for x in all_stores]
        prep.return_store_ids = [x.id for x in all_stores]
        dest = (ctx.points.get(o.delivery_point_id) if o.delivery_point_id else None) or GeoPoint(o.delivery_lat, o.delivery_lng)
        prep.candidates = ctx.policy.rank(RiderCandidate(r.id, r.idle_since, rider_point(ctx, r)) for r in riders)
        prep.rider_versions = {r.id: r.version for r in riders}
    # ---- network, outside any transaction: one table call per profile covering every candidate ----
    prep.store_pt, prep.dest = store_pt, dest
    origins = [c.location for c in prep.candidates] + [store_pt]
    table = ctx.planner.base_table(origins, [store_pt, dest])
    for c, row in zip(prep.candidates, table):
        prep.to_store[c.rider_id] = row[0]
    prep.to_customer = table[-1][1]
    if ctx.settings.rider_return_to_store:
        prep.return_legs = ctx.planner.base_table([dest], all_store_pts)[0]
    return prep


def dispatch_order(session: Session, ctx, order_id, prep: DispatchPrep | None = None) -> str:
    """Handle one DispatchRequested. Safe to repeat: re-reads current state under lock."""
    prep = prep or prepare(ctx, order_id)
    o = session.get(Order, prep.order_id, with_for_update=True, populate_existing=True)
    if o is None:
        raise Deferred(f"order {order_id} not visible yet")
    if o.status not in DISPATCHABLE_ORDER_STATUSES:
        return "not_dispatchable"
    if active_assignment(session, o.id) is not None:
        return "already_assigned"
    if prep.skip:
        raise StaleSnapshot(f"snapshot said {prep.skip} but the order is dispatchable now")
    if o.version != prep.order_version:
        raise StaleSnapshot(f"order version {prep.order_version} -> {o.version}")
    from app.services.fencing import check as fence_check
    fence_check(session, ctx)  # Step 7: only the current lease holder may write (checked in THIS transaction)
    from app.services.faults import fail_if
    fail_if(ctx, "safety_guard")  # drill: Safety Guard unavailable -> no new assignment (fails closed)
    state = current_condition(session, lock=True)
    if state.version != prep.state.version:
        raise StaleSnapshot(f"travel condition {prep.state.tag} -> {state.tag}")

    if not prep.candidates:
        return _mark_waiting(session, ctx, o, "ONLY_DECLINED_RIDERS_IDLE" if prep.excluded_idle else "NO_IDLE_RIDER")

    profile = ctx.planner.profile(state)
    cust = prep.to_customer.for_profile(profile) if prep.to_customer else None
    if leg_s(cust) is None:
        return _hold_for_routing(session, ctx, o, "store -> customer")
    v2 = ctx.settings.ruleset == "v2"
    if v2:
        from app.services.closures_live import allowed
        from app.services.rain_live import new_trips_allowed
        if not new_trips_allowed(session):
            return _mark_waiting(session, ctx, o, "SEVERE_RAIN_NO_NEW_TRIPS")
        if not allowed(ctx, prep.store_pt, prep.dest, leg_m(cust)):
            return _mark_waiting(session, ctx, o, "CLOSURE_HOLD", {"leg": "store -> customer"})

    now = ctx.clock.now()
    ret = _return_leg(prep, profile)
    picked: dict[str, tuple] = {}

    def evaluate(cand):
        legs = prep.to_store.get(cand.rider_id)
        cell = legs.for_profile(profile) if legs else None
        if leg_s(cell) is None:
            return Skip("routing_unavailable" if cell is None else "no_route")
        if v2 and not allowed(ctx, cand.location, prep.store_pt, leg_m(cell)):
            return Skip("closure_hold")
        r = session.execute(
            select(Rider).where(Rider.id == cand.rider_id, Rider.status == RiderStatus.IDLE.value,
                                Rider.version == prep.rider_versions[cand.rider_id])
            .with_for_update(skip_locked=True).execution_options(populate_existing=True)
        ).scalars().first()
        if r is None:  # taken by a concurrent dispatch, changed state or moved since routing
            return Skip("changed_since_routing")
        trip = plan_trip(ctx, o, leg_s(cell), leg_m(cell), state, now, return_leg=ret)
        picked[cand.rider_id] = (r, legs, cell)
        return Evaluation(ledger_of(r), trip, r.shift_end_at)

    sel = select_rider(prep.candidates, evaluate, ctx.limits, now)  # shared baseline rule
    blocked = sel.blocked
    if sel.rider_id is not None:
        r, legs, cell = picked[sel.rider_id]
        trip, decision = sel.trip, sel.decision
        a = Assignment(
            order_id=o.id, rider_id=r.id, status=AssignmentStatus.OFFERED.value, policy=ctx.policy.name,
            plan_distance_km=trip.distance_km, plan_to_store_s=trip.to_store_s, plan_wait_s=trip.wait_at_store_s,
            plan_to_customer_s=trip.to_customer_s, plan_handover_s=trip.handover_s,
            plan_cautious_s=decision.cautious_trip_s, route_label=f"road ({cell.source}, {profile})",
            base_to_store_dry_s=leg_s(legs.dry), base_to_store_rain_s=leg_s(legs.rain),
            dist_to_store_dry_m=leg_m(legs.dry), dist_to_store_rain_m=leg_m(legs.rain),
            rider_point_id=r.point_id, condition=state.condition, condition_version=state.version,
            routing_info={"dry": provenance(legs.dry), "rain": provenance(legs.rain), "condition": state.tag,
                          "return_s": trip.return_s, "return_legs": _return_info(prep),
                          "return_store": (_return_info(prep).get(profile) or [None, None, None])[2]},
            offered_at=now, expires_at=now + timedelta(seconds=ctx.settings.offer_timeout_seconds),
        )
        SqlAssignmentBook(session, ctx.clock).open_row(a)  # shared contract: no double booking
        set_rider_status(session, ctx, r, RiderStatus.BUSY, reason="offer")
        o.dispatch_waiting_since, o.dispatch_wait_reason = None, None
        bump(o, ctx)
        emit(session, ctx, E.ASSIGNMENTS, "AssignmentOffered", entity_type="assignment", entity_id=a.id,
             version=a.version, payload={"status": a.status, "expires_at": a.expires_at.isoformat()},
             order_id=o.id, rider_id=r.id, store_id=o.store_id, customer_id=o.customer_id)
        emit_order(session, ctx, o, "OrderRiderOffered", {"rider_id": r.id})
        audit(session, ctx, "dispatch", "assignment.offer", "assignment", a.id,
              {"order_id": str(o.id), "rider_id": r.id, "blocked": blocked, "condition": state.tag,
               "cautious_s": decision.cautious_trip_s})
        return "offered"

    if blocked and all(v == ["routing_unavailable"] for v in blocked.values()):
        return _hold_for_routing(session, ctx, o, "riders -> store")
    if blocked and all(v == ["changed_since_routing"] for v in blocked.values()):
        raise StaleSnapshot("every candidate changed since routing")
    return _mark_waiting(session, ctx, o, "ALL_RIDERS_BLOCKED_BY_SAFETY", {"blocked": blocked})


def _nearest_return(prep: DispatchPrep, profile: str):
    """The NEAREST store by road from the customer (shared rule) for one base profile, or None."""
    if not prep.return_legs:
        return None
    ids = prep.return_store_ids or [str(i) for i in range(len(prep.return_legs))]
    opts = [StoreOption(ids[i], leg_s(b.for_profile(profile)), leg_m(b.for_profile(profile)))
            for i, b in enumerate(prep.return_legs) if leg_s(b.for_profile(profile)) is not None]
    return nearest_store(opts)


def _return_leg(prep: DispatchPrep, profile: str):
    """Base (seconds, metres) of the ride from the customer back to the NEAREST store (shared rule)."""
    if not prep.return_legs:
        return None
    best = _nearest_return(prep, profile)
    return (best.planned_s, best.distance_m) if best else (None, None)


def _return_info(prep: DispatchPrep) -> dict:
    """Both profiles' base return legs [seconds, metres, store], saved on the offer so that acceptance (and a
    later condition change) re-checks the same full trip without a network call."""
    out = {}
    for prof in ("dry", "rain"):
        best = _nearest_return(prep, prof)
        if best is not None:
            out[prof] = [best.planned_s, best.distance_m, best.store_id]
    return out


def _hold_for_routing(session, ctx, o: Order, what: str) -> str:
    raise_alert(session, ctx, "assignment_held_routing",
                f"Assignment held for order {str(o.id)[:8]}: no travel time ({what}) from live OSRM, "
                "matching matrix or cache.",
                severity="critical", entity_type="order", entity_id=o.id,
                dedupe_key=f"assignment_held_routing:{o.id}")
    return _mark_waiting(session, ctx, o, "ROUTING_UNAVAILABLE")
