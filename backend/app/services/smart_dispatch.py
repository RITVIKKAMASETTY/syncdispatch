"""Live Step 4 dispatch (DISPATCH_POLICY=smart): the SAME SmartDispatchPolicy as the benchmark, fed from PostgreSQL.

cycle(ctx, policy):
  1. snapshot (one read transaction): waiting orders, riders idle now or free within the planning window, travel
     condition version. Road values come from the local all-to-all matrices (planning data, no network call).
  2. policy.plan(view) -> due offers (the rest stay tentative inside the policy).
  3. each offer is committed in its OWN transaction: orders locked in id order, rider locked (SKIP LOCKED), versions
     and condition re-checked, Safety Guard on the full trip, trip + assignments created through the shared
     AssignmentBook (one active trip per rider, one active assignment per order). Any change -> no assignment;
     the next cycle plans again. Explanations are stored (bounded).
The dispatch worker calls cycle() for grouped events (<= 500 ms of real time) and on a 5 s simulated timer.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import select

from app.adapters.bus.outbox import emit
from app.adapters.db.ledgers import SqlAssignmentBook
from app.adapters.db.models import Assignment, DecisionExplanation, Order, Rider, Store, Trip
from app.adapters.routing.matrix import MatrixMiss
from app.domain import dispatch_plan as dp
from app.domain import events as E
from app.domain import safety_guard
from app.domain.flow import BreakPolicy, StoreOption, nearest_store
from app.domain.ledgers import DoubleBooking
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, DISPATCHABLE_ORDER_STATUSES, AssignmentStatus, OrderStatus, RiderStatus
from app.logging import get_logger
from app.services.common import audit, bump, emit_order, ledger_of, pick_remaining_s, set_rider_status
from app.services.dispatch import EXCLUDED_AFTER, _mark_waiting
from app.services.travel import current_condition

log = get_logger("smart-dispatch")
ACTIVE = [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]


class _Roads:
    def __init__(self, ctx, stores: list[str]):
        self.m, self.stores = ctx.routing.matrix, stores
        self._c: dict = {}
        self.ctx = ctx

    def leg(self, profile, a, b):
        if a == b:
            return (0.0, 0.0)
        k = (profile, a, b)
        if k not in self._c:
            try:
                self._c[k] = self.m.pair(profile, a, b) if self.m is not None and a and b else None
            except MatrixMiss:
                self._c[k] = None
            if self._c[k] is not None and self.ctx.settings.ruleset == "v2":
                from app.services.closures_live import allowed
                if not allowed(self.ctx, a, b, self._c[k][1]):
                    self._c[k] = None  # Step 6: cannot be proved to avoid a closed road
        return self._c[k]

    def nearest(self, profile, point):
        return nearest_store(StoreOption(s, x[0], x[1]) for s in self.stores if (x := self.leg(profile, point, s)))

    def return_leg(self, profile, point):
        t = self.nearest(profile, point)
        return (t.planned_s, t.distance_m) if t else None


def snapshot(ctx, policy_cfg: dict):
    from app.sim.smart_policy import PlanView
    now = ctx.clock.now()
    window = policy_cfg.get("planning_window_s", 600)
    with ctx.session_factory() as s:
        state = current_condition(s)
        stores = list(s.execute(select(Store.id).order_by(Store.id)).scalars())
        roads = _Roads(ctx, stores)
        active = {a.order_id for a in s.execute(select(Assignment).where(Assignment.status.in_(ACTIVE))).scalars()}
        orders = []
        for o in s.execute(select(Order).where(Order.status.in_([x.value for x in DISPATCHABLE_ORDER_STATUSES]))
                           .order_by(Order.created_at, Order.id)).scalars():
            if o.id in active or not o.delivery_point_id:
                continue
            excl = frozenset(s.execute(select(Assignment.rider_id).where(
                Assignment.order_id == o.id, Assignment.status.in_(EXCLUDED_AFTER))).scalars())
            packed = o.status == OrderStatus.PACKED.value
            ready = 0.0 if packed else max(30.0, pick_remaining_s(ctx, o, now))  # estimate, never the actual finish
            orders.append(dp.OrderSnap(str(o.id), o.store_id, o.delivery_point_id, (now - o.created_at).total_seconds(),
                                       ready, (now - o.packed_at).total_seconds() if packed and o.packed_at else None,
                                       excl))
        busy = {}
        for a in s.execute(select(Assignment).where(Assignment.status.in_(ACTIVE))).scalars():
            t0 = a.accepted_at or a.offered_at
            tot = (a.plan_to_store_s + a.plan_wait_s + a.plan_to_customer_s + a.plan_handover_s
                   + float((a.routing_info or {}).get("return_s") or 0.0))
            end = (t0 - now).total_seconds() + tot
            loc = (a.routing_info or {}).get("return_store")
            busy[a.rider_id] = max(busy.get(a.rider_id, (0, None))[0], end), loc
        riders = []
        v2 = ctx.settings.ruleset == "v2"
        severe = False
        shortage = "NORMAL"
        if v2:
            from app.services import rain_live, shortage_live
            severe = not rain_live.new_trips_allowed(s)
            shortage = shortage_live.current(s).level
        for r in s.execute(select(Rider).order_by(Rider.id)).scalars():
            if r.status == RiderStatus.OFF_DUTY.value or not r.point_id:
                continue
            if v2 and (severe or r.stopped_at is not None or (r.paused_until is not None and r.paused_until > now)):
                continue  # Step 6: SEVERE = no new trips; stopped / paused riders get no new work
            if r.shift_end_at is not None and r.shift_end_at <= now:
                continue
            led = ledger_of(r)
            if r.status == RiderStatus.IDLE.value:
                free, loc, idle = 0.0, r.point_id, True
            elif r.status == RiderStatus.RETURNING.value:
                free = (r.return_eta_at - now).total_seconds() if r.return_eta_at else 60.0
                free, loc, idle = (free if free > 0 else 60.0), r.return_store_id or r.point_id, False
            elif r.status == RiderStatus.BUSY.value and r.id in busy:
                free, loc = busy[r.id]
                free, loc, idle = (free if free > 0 else 60.0), loc or r.point_id, False
            elif r.status == RiderStatus.ON_BREAK.value and r.segment_started_at is not None:
                free = (r.segment_started_at - now).total_seconds() + ctx.limits.required_break_s
                free, loc, idle = max(0.0, free), r.point_id, False
            else:
                continue
            if free > window:
                continue
            riders.append(dp.RiderSnap(r.id, free, loc, idle, led, r.shift_end_at, 0.5, r.planned_break_after_s))
    pctx = dp.PlanCtx(now, state.condition, ctx.rules, ctx.limits, ctx.settings.sim_service_window_s, roads.leg,
                      roads.return_leg, BreakPolicy(), shortage=shortage)
    return PlanView(pctx, tuple(orders), tuple(riders), 0.0), state, roads


def commit_offer(ctx, off, state, roads) -> str:
    now = ctx.clock.now()
    plan = off.calc.plan
    with ctx.session_factory() as s, s.begin():
        from app.services.fencing import check as fence_check
        fence_check(s, ctx)  # Step 7: only the current lease holder may write (checked in THIS transaction)
        from app.services.faults import fail_if
        fail_if(ctx, "safety_guard")  # drill: Safety Guard unavailable -> no new assignment (fails closed)
        orders = []
        for oid in sorted(off.orders):
            o = s.get(Order, uuid.UUID(oid), with_for_update=True, populate_existing=True)
            if o is None or o.status not in [x.value for x in DISPATCHABLE_ORDER_STATUSES]:
                return "stale_order"
            if s.execute(select(Assignment.id).where(Assignment.order_id == o.id,
                                                     Assignment.status.in_(ACTIVE))).first():
                return "already_assigned"
            orders.append(o)
        if current_condition(s, lock=True).version != state.version:
            return "stale_condition"
        r = s.execute(select(Rider).where(Rider.id == off.rider_id, Rider.status == RiderStatus.IDLE.value)
                      .with_for_update(skip_locked=True).execution_options(populate_existing=True)).scalars().first()
        if r is None:
            return "rider_changed"
        dec = safety_guard.check(ctx.limits, ledger_of(r), plan, now, phase="offer", available_until=r.shift_end_at)
        if not dec.allowed:
            return "safety_guard:" + ",".join(dec.reasons)
        by_id = {str(o.id): o for o in orders}
        seq = [by_id[x] for x in off.orders]
        store = seq[0].store_id
        ret_store = roads.nearest(ctx.planner.profile(state), seq[-1].delivery_point_id)
        ret_legs = {p: list(x) + [t.store_id] for p in ("dry", "rain")
                    if (t := roads.nearest(p, seq[-1].delivery_point_id)) and (x := (t.planned_s, t.distance_m))}
        trip = Trip(id=uuid.uuid4(), rider_id=r.id, store_id=store, status="ACTIVE", order_count=len(seq),
                    sequence=[str(o.id) for o in seq], plan={**asdict(plan), "return_store": ret_store.store_id
                                                            if ret_store else store}, created_at=now)
        rows = []
        for o in seq:
            dry, rain = roads.leg("dry", r.point_id, store), roads.leg("rain", r.point_id, store)
            rows.append(Assignment(
                order_id=o.id, rider_id=r.id, status=AssignmentStatus.OFFERED.value, policy=f"smart:{off.explanation['policy_version']}",
                plan_distance_km=plan.distance_km, plan_to_store_s=plan.to_store_s, plan_wait_s=plan.wait_at_store_s,
                plan_to_customer_s=plan.to_customer_s, plan_handover_s=plan.handover_s,
                plan_cautious_s=dec.cautious_trip_s, route_label=f"road (matrix, {len(seq)}-order trip)",
                base_to_store_dry_s=dry[0] if dry else None, base_to_store_rain_s=rain[0] if rain else None,
                dist_to_store_dry_m=dry[1] if dry else None, dist_to_store_rain_m=rain[1] if rain else None,
                rider_point_id=r.point_id, condition=state.condition, condition_version=state.version,
                routing_info={"return_s": plan.return_s, "return_legs": ret_legs,
                              "return_store": ret_store.store_id if ret_store else store,
                              "trip_sequence": [str(x.id) for x in seq], "condition": state.tag},
                offered_at=now, expires_at=now + timedelta(seconds=ctx.settings.offer_timeout_seconds)))
        try:
            SqlAssignmentBook(s, ctx.clock).open_trip_row(trip, rows)
        except DoubleBooking:
            return "double_booking_prevented"
        set_rider_status(s, ctx, r, RiderStatus.BUSY, reason="offer")
        for o, a in zip(seq, rows):
            o.dispatch_waiting_since, o.dispatch_wait_reason = None, None
            bump(o, ctx)
            emit(s, ctx, E.ASSIGNMENTS, "AssignmentOffered", entity_type="assignment", entity_id=a.id,
                 version=a.version, payload={"status": a.status, "expires_at": a.expires_at.isoformat(),
                                             "trip_id": str(trip.id), "orders": trip.sequence},
                 order_id=o.id, rider_id=r.id, store_id=o.store_id, customer_id=o.customer_id)
            emit_order(s, ctx, o, "OrderRiderOffered", {"rider_id": r.id, "batched": len(seq) == 2})
            s.add(DecisionExplanation(order_id=o.id, assignment_id=a.id, created_at=now,
                                      explanation={**off.explanation, "trip_id": str(trip.id)}))
        audit(s, ctx, "dispatch", "trip.offer", "trip", trip.id, {"orders": trip.sequence, "rider_id": r.id})
    return "offered"


def mark_waiting(ctx, reasons: dict) -> None:
    for oid, reason in list(reasons.items())[:200]:
        with ctx.session_factory() as s, s.begin():
            o = s.get(Order, uuid.UUID(oid), with_for_update=True)
            if o is not None and o.status in [x.value for x in DISPATCHABLE_ORDER_STATUSES]:
                _mark_waiting(s, ctx, o, reason.upper()[:48])


def cycle(ctx, policy) -> dict:
    """One planning cycle. Returns timing per stage (seconds) for the latency report."""
    t0 = time.perf_counter()
    view, state, roads = snapshot(ctx, policy.cfg)
    t1 = time.perf_counter()
    res = policy.plan(view)
    t2 = time.perf_counter()
    outcomes = [commit_offer(ctx, off, state, roads) for off in res.offers]
    mark_waiting(ctx, {k: v for k, v in res.waiting_reasons.items()})
    t3 = time.perf_counter()
    return {"snapshot_s": t1 - t0, "plan_s": t2 - t1, "commit_s": t3 - t2, "orders": len(view.orders),
            "riders": len(view.riders), "offers": outcomes, "method": res.stats.get("method")}
