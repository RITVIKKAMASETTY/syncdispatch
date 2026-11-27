"""Live capacity check at checkout (Step 3; on in live replay). Gathers the numbers from PostgreSQL and asks
the SHARED rules: domain.capacity.rider_window (per rider) and domain.capacity.decide (the decision).

Runs inside the checkout transaction with no network call: travel times come from the local all-to-all
matrices (fail closed for a rider or order without matrix data). Planning estimates only - hidden actual
picking or travel times are never used.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Order, Rider, Store
from app.adapters.routing.matrix import MatrixMiss
from app.domain import capacity as cap
from app.domain.flow import StoreOption, nearest_store
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, DISPATCHABLE_ORDER_STATUSES, OrderStatus, RiderStatus
from app.services.common import base_to_customer, ledger_of
from app.services.travel import ConditionState


def rules_from_settings(s) -> cap.CapacityRules:
    return cap.CapacityRules(window_s=s.capacity_window_s, accept_max=s.capacity_accept_max,
                             warn_max=s.capacity_warn_max, max_quote_s=s.capacity_max_quote_s,
                             stress_bypass=s.capacity_stress_bypass)


class _Roads:
    """Planned road times between known points from the local matrices (cached for one decision)."""

    def __init__(self, ctx, state: ConditionState, now: datetime, store_ids: list[str]):
        self.ctx, self.state, self.now = ctx, state, now
        self.profile = ctx.planner.profile(state)
        self.m = ctx.routing.matrix
        self.stores = store_ids
        self._t: dict[tuple[str, str], float | None] = {}
        self._ret: dict[str, StoreOption | None] = {}

    def base(self, a: str | None, b: str | None):
        if self.m is None or not a or not b:
            return None
        try:
            return self.m.pair(self.profile, a, b)
        except MatrixMiss:
            return None

    def travel(self, a: str, b: str) -> float | None:
        if a == b:
            return 0.0
        k = (a, b)
        if k not in self._t:
            leg = self.base(a, b)
            self._t[k] = self.ctx.planner.planned(leg[0], self.state, self.now) if leg else None
        return self._t[k]

    def return_target(self, point: str | None) -> StoreOption | None:
        """Shared rule: the nearest store by road from the delivery point."""
        if point not in self._ret:
            opts = []
            for sid in self.stores:
                leg = self.base(point, sid)
                if leg is not None:
                    opts.append(StoreOption(sid, leg[0], leg[1]))
            self._ret[point] = nearest_store(opts)
        return self._ret[point]


def decide_for(session: Session, ctx, order: Order, store_id: str, state: ConditionState) -> cap.CapacityResult:
    s, lim = ctx.settings, ctx.limits
    rules = rules_from_settings(s)
    w = rules.window_s
    now = ctx.clock.now()
    stores = [x for x in session.execute(select(Store.id).order_by(Store.id)).scalars()]
    roads = _Roads(ctx, state, now, stores)
    handover = ctx.planner.handover_s(state)
    pick_s = s.eta_pick_minutes * 60  # planning estimate of one order's picking time (no hidden values)

    # ---- riders ----
    active = {a.rider_id: (a, o) for a, o in session.execute(
        select(Assignment, Order).join(Order, Order.id == Assignment.order_id)
        .where(Assignment.status.in_([x.value for x in ACTIVE_ASSIGNMENT_STATUSES]))).all()}
    windows, committed = [], 0.0
    for r in session.execute(select(Rider).order_by(Rider.id)).scalars():
        if r.shift_end_at is not None and r.shift_end_at <= now:
            continue
        started = r.status != RiderStatus.OFF_DUTY.value
        if not started and (r.shift_start_at is None or r.shift_start_at <= now):
            continue  # off duty and not scheduled later today (ended, or did not show up)
        led = ledger_of(r) if started else None
        end_s = ((r.shift_end_at - now).total_seconds() if r.shift_end_at is not None
                 else lim.max_shift_s - (led.current_shift_seconds(now) if led else 0.0))
        busy_until, location = 0.0, r.point_id or ""
        if r.status == RiderStatus.BUSY.value and r.id in active:
            a, o = active[r.id]
            t0 = a.accepted_at or a.offered_at
            total = (a.plan_to_store_s + a.plan_wait_s + a.plan_to_customer_s + a.plan_handover_s
                     + float((a.routing_info or {}).get("return_s") or 0.0))
            busy_until = (t0 - now).total_seconds() + total
            location = (a.routing_info or {}).get("return_store") or o.store_id
        elif r.status == RiderStatus.RETURNING.value:
            busy_until = (r.return_eta_at - now).total_seconds() if r.return_eta_at else 0.0
            location = r.return_store_id or location
        break_end = None
        if r.status == RiderStatus.ON_BREAK.value and r.segment_started_at is not None:
            break_end = (r.segment_started_at - now).total_seconds() + lim.required_break_s
        snap = cap.RiderSnapshot(
            rider_id=r.id, status=r.status if started else None,
            start_s=(r.shift_start_at - now).total_seconds() if r.shift_start_at else 0.0, end_s=end_s,
            busy_until_s=busy_until, break_end_s=break_end, location=location,
            work_s=led.current_work_seconds(now) if led else None,
            shift_s=led.current_shift_seconds(now) if led else None, break_after_s=r.planned_break_after_s)
        win, busy = cap.rider_window(lim, w, snap)  # shared rule
        committed += busy
        windows.append(win)

    # ---- accepted orders still waiting for a rider (committed work, served first) ----
    assigned = {o.id for _, o in active.values()}
    queued = []
    picking_work: dict[str, list[float]] = {}
    for q in session.execute(select(Order).where(
            Order.status.in_([x.value for x in DISPATCHABLE_ORDER_STATUSES]), Order.id != order.id)
            .order_by(Order.created_at, Order.id)).scalars():
        rem = _pick_remaining(q, now, pick_s)
        if q.status in (OrderStatus.CONFIRMED.value, OrderStatus.PICKING.value):
            picking_work.setdefault(q.store_id, []).append(rem)
        if q.id in assigned:
            continue
        trip = _trip(roads, q.store_id, q.delivery_point_id, base_to_customer(q, roads.profile), rem, handover,
                     lim.caution_factor, state, now, ctx)
        queued.append(trip)
        committed += cap.clip(0.0, trip.duration_after_store_s(), w)

    # ---- the new order ----
    work = picking_work.get(store_id, [])
    pickers = max(1, s.store_pickers_default)
    ready = (0.0 if len(work) < pickers else sum(work) / pickers) + pick_s
    trip = _trip(roads, store_id, order.delivery_point_id, base_to_customer(order, roads.profile), ready, handover,
                 lim.caution_factor, state, now, ctx)
    est_new = trip.to_customer_s + trip.handover_s + trip.return_s
    return cap.decide(rules, windows, committed, trip, est_new, roads.travel, queued)


def _pick_remaining(o: Order, now: datetime, pick_s: float) -> float:
    if o.status in (OrderStatus.PACKED.value, OrderStatus.PICKED_UP.value):
        return 0.0
    if o.status == OrderStatus.PICKING.value and o.picking_started_at is not None:
        return max(0.0, pick_s - (now - o.picking_started_at).total_seconds())
    return pick_s


def _trip(roads: _Roads, store_id: str, point: str | None, base_cust: float | None, ready_s: float, handover: float,
          caution: float, state, now, ctx) -> cap.NewTrip:
    to_cust = ctx.planner.planned(base_cust, state, now) if base_cust is not None else None
    ret = roads.return_target(point)
    ret_s = ctx.planner.planned(ret.planned_s, state, now) if ret else None
    # missing road data -> an infinite trip: never feasible, so the order is refused rather than guessed
    return cap.NewTrip(store_id, ready_s, to_cust if to_cust is not None else float("inf"), handover,
                       ret_s if ret_s is not None else float("inf"), ret.store_id if ret else store_id, caution)
