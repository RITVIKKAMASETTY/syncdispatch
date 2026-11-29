"""Benchmark simulator (SimPy, one process, simulated clock, in-memory state, MatrixRouting, no network).

The engine owns the WORLD (tape feeding, picker pools, rider movement legs, hidden travel delay, weather) and
calls the SHARED rules for every decision:
  store choice  -> domain.flow.rank_stores            stock        -> StockLedger contract (memory)
  capacity      -> domain.capacity.decide              offers       -> policy (rank) + domain.flow.select_rider
  trip / guard  -> domain.flow.plan_trip + safety_guard (incl. return leg and scheduled shift end)
  travel time   -> domain.travel.TravelRules.adjust    ETA          -> capacity quote (same ETA formula)
  breaks        -> domain.flow.break_due               work limits  -> domain.work.WorkLedger
  state changes -> domain.states transitions           assignments  -> AssignmentBook contract (memory)

Repeatability: time comes only from SimPy; randomness only from keyed streams on the tape; events at the same
time are ordered by (time, sequence). Wall-clock decision latency is recorded OUTSIDE the event log.
"""
from __future__ import annotations

import time as wallclock
from dataclasses import replace
from zoneinfo import ZoneInfo
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import simpy

from app.domain import capacity as cap
from app.domain import safety_guard
from app.domain.eta import BaselineEtaEstimator
from app.domain.flow import BreakPolicy, StoreOption, break_due, nearest_store, rank_stores, should_end_shift
from app.domain.safety_guard import SafetyLimits
from app.domain.states import (
    AssignmentStatus,
    OrderStatus,
    RiderStatus,
    assignment_transition,
    order_transition,
    rider_transition,
)
from app.domain.travel import TravelRules
from app.domain.work import WorkLedger
from app.ports import EtaInput
from app.sim.memory import MemoryAssignmentBook, MemoryStockLedger
from app.sim.policies import CandidateView, OrderView, PolicyView
from app.sim.rng import clipped_lognormal, stream
from app.sim.tape import Tape, planned_pick_s
from app.domain import dispatch_plan as dpl
from app.domain.store_selection import RoadTimeStoreSelection, StoreCandidate

SEVERITY = {"DRY": 0, "LIGHT": 1, "HEAVY": 2}
FINAL = {"DELIVERED", "REFUSED_STOCK", "REFUSED_CAPACITY", "CANCELLED"}


class SimClock:
    """The benchmark Clock: simulated time only (never the system time)."""

    def __init__(self, env: simpy.Environment, midnight_utc: datetime):
        self.env, self.midnight = env, midnight_utc

    def now(self) -> datetime:
        return self.midnight + timedelta(seconds=self.env.now)

    def at(self, t: float) -> datetime:
        return self.midnight + timedelta(seconds=t)


@dataclass
class SimOrder:
    id: str
    origin: str
    t: float
    point: str
    basket: dict
    units: int
    mode: str
    backup: str | None
    pick_s: float  # hidden until picking ends
    handover_factor: float  # hidden until handover ends
    planned_pick_s: float
    status: str = "ATTEMPTED"
    outcome: str | None = None
    store: str | None = None
    stock_available: bool = False
    first_eta_t: float | None = None
    capacity: dict = field(default_factory=dict)
    rider: str | None = None
    assignment: str | None = None
    confirm_t: float | None = None
    pick_start_t: float | None = None
    packed_t: float | None = None
    offer_t: float | None = None
    at_store_t: float | None = None
    collected_t: float | None = None
    delivered_t: float | None = None
    waiting_since_t: float | None = None
    features: dict = field(default_factory=dict)
    packed_event: object = None
    customer_eta_t: float | None = None  # Step 5: display-only model ETA (never used by capacity or dispatch)


@dataclass
class SimRider:
    id: str
    shift_start: float
    shift_end: float
    start_store: str
    break_after: float
    template: int
    absent: bool
    status: RiderStatus = RiderStatus.OFF_DUTY
    ledger: WorkLedger | None = None
    point: str = ""
    idle_since_t: float | None = None
    order: str | None = None
    free_at_t: float = 0.0
    next_free_point: str = ""
    proc: object = None
    in_leg: bool = False
    break_end_t: float | None = None
    started: bool = False
    ended: bool = False
    on_t: float | None = None
    off_t: float | None = None
    km: float = 0.0
    trips: int = 0
    time: dict = field(default_factory=lambda: {"to_store": 0.0, "wait": 0.0, "delivery": 0.0, "handover": 0.0,
                                                "return": 0.0, "break": 0.0, "standby": 0.0})


@dataclass
class EngineConfig:
    limits: SafetyLimits
    rules: TravelRules
    capacity: cap.CapacityRules
    travel: dict
    cfg: dict
    break_policy: BreakPolicy = field(default_factory=BreakPolicy)


class RoadLookup:
    """The ONLY routing access a policy gets: base road values from the matrix (planning data) and the nearest
    store. Holds no reference to the engine, the tape or any hidden value."""
    __slots__ = ("_matrix", "_stores", "_cache")

    def __init__(self, matrix, stores: list[str]):
        self._matrix, self._stores, self._cache = matrix, tuple(stores), {}

    def leg(self, profile: str, a: str, b: str):
        if a == b:
            return (0.0, 0.0)
        k = (profile, a, b)
        if k not in self._cache:
            self._cache[k] = self._matrix.pair(profile, a, b)
        return self._cache[k]

    def return_leg(self, profile: str, point: str):
        t = nearest_store(StoreOption(s, leg[0], leg[1]) for s in self._stores if (leg := self.leg(profile, point, s)))
        return (t.planned_s, t.distance_m) if t else None


class Engine:
    def __init__(self, tape: Tape, ec: EngineConfig, matrix, policy):
        self.tape, self.matrix, self.policy = tape, matrix, policy
        self.ec = replace(ec, capacity=replace(ec.capacity, stress_bypass=tape.stress_bypass_capacity))
        self.env = simpy.Environment(initial_time=0)
        self.clock = SimClock(self.env, tape.day_midnight_utc())
        self.stock = MemoryStockLedger(tape.initial_stock)
        self.book = MemoryAssignmentBook()
        self.eta = BaselineEtaEstimator(pick_s=180.0, handover_s=ec.rules.base_handover_s, assumed_arrival_s=180.0)
        self.cond, self.cond_version = "DRY", 1
        self.orders: dict[str, SimOrder] = {}
        self.riders: dict[str, SimRider] = {}
        self.stores = sorted(tape.initial_stock)
        self.pick_queue: dict[str, deque] = {s: deque() for s in self.stores}
        self.pick_busy: dict[str, int] = {s: 0 for s in self.stores}
        self.picking: dict[str, dict[str, float]] = {s: {} for s in self.stores}  # order -> pick start
        self.waiting: deque[SimOrder] = deque()
        self.events: list = []
        self._seq = 0
        self.latency: list[tuple] = []  # (sim t, order, compute s, queue s) - OUTSIDE the event log
        self._dispatch_pending = False
        self.max_active = (0, 0.0)
        self.roads = RoadLookup(matrix, self.stores)
        # Step 4: a planning-cycle policy (SmartDispatchPolicy) and/or a different store choice. The baseline has
        # neither, so its code paths below are exactly the Step 3 ones.
        self.cycle = bool(getattr(policy, "cycle", False))
        sp = getattr(policy, "store_policy", None)
        self.store_policy = None if sp is None or isinstance(sp, RoadTimeStoreSelection) else sp
        self.smart_cfg = getattr(policy, "cfg", None) or {}
        self.explanations: dict[str, dict] = {}
        self.trip_size: dict[str, int] = {}
        self.excluded: dict[str, set] = {}
        self._seen: set[str] = set()
        self.cycle_stats = {"cycles": 0, "max_compute_s": 0.0, "splits": {}, "rain_alerts": 0}
        # Step 5 (all off for the baseline and the frozen Step 4 method)
        self._pick_err, self._leg_ratio = deque(maxlen=30), deque(maxlen=30)
        self.eta_model = getattr(policy, "eta_model", None)
        self.standby_cfg = getattr(policy, "standby", None)
        self.standby_stats = {"rounds": 0, "advised": 0, "accepted": 0, "declined": 0, "moves_s": 0.0, "moves_m": 0.0,
                              "paused_stale": 0, "blocked_unsafe": 0, "source": None}
        self._advice_at: dict[str, float] = {}
        if self.standby_cfg:
            from app.ml.runtime import Forecaster, LiveDay
            self.forecaster = Forecaster(self.standby_cfg["model"])
            self.standby_stats["source"] = self.forecaster.source
            self.live_day = LiveDay(tape, self.forecaster.grid, self.forecaster.point_xy)

    # ------------------------------------------------------------------ helpers
    def log(self, _type: str, **data) -> None:
        self._seq += 1
        self.events.append((self.env.now, self._seq, _type, data))  # exact simulated time

    def dt(self, t: float | None = None) -> datetime:
        return self.clock.at(self.env.now if t is None else t)

    def base(self, profile: str, a: str, b: str):
        return self.roads.leg(profile, a, b)

    def profile(self, cond: str | None = None) -> str:
        return self.ec.rules.rule(cond or self.cond).base_profile

    def planned(self, base_s: float, cond: str | None = None, t: float | None = None) -> float:
        return self.ec.rules.adjust(base_s, cond or self.cond, self.dt(t))

    def return_target(self, point: str, cond: str | None = None) -> StoreOption | None:
        prof = self.profile(cond)
        opts = [StoreOption(s, leg[0], leg[1]) for s in self.stores if (leg := self.base(prof, point, s))]
        return nearest_store(opts)

    def pickers(self, store: str, t: float) -> int:
        n = self.tape.pickers["default"]
        for a, b, k in self.tape.pickers["windows"]:
            if a <= t < b:
                n = k
        return n

    def active_orders(self) -> int:
        return sum(1 for o in self.orders.values() if o.confirm_t is not None and o.outcome is None)

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        env, tape = self.env, self.tape
        self.log("RUN_START", scenario=tape.scenario, seed=tape.seed, policy=self.policy.name,
                 tape_sha256=tape.sha256, stock=self.stock.totals())
        self.log("STOCK_INITIAL", stock=tape.initial_stock)
        for r in tape.riders:
            sr = SimRider(r.id, r.shift_start, r.shift_end, r.start_store, r.planned_break_after_s, r.template, r.absent)
            self.riders[r.id] = sr
            env.process(self._rider_shift(sr))
        env.process(self._feed_orders())
        env.process(self._feed_restocks())
        env.process(self._feed_weather())
        env.process(self._picker_windows())
        env.process(self._sweeper())
        if self.cycle:
            env.process(self._cycle_timer())
        if self.standby_cfg:
            env.process(self._standby_loop())
        env.run(until=tape.hard_stop_s)
        self._finish()

    def _finish(self) -> None:
        for o in self.orders.values():
            if o.outcome is None:
                o.outcome = "UNFINISHED"
                self.log("ORDER_UNFINISHED", order=o.id, status=o.status)
        for r in self.riders.values():
            if r.started and not r.ended:
                self.log("RIDER_UNFINISHED", rider=r.id, status=r.status.value)
        self.log("RUN_END", stock=self.stock.totals(), consumed=self.stock.consumed_units,
                 restocked=self.stock.restocked_units)

    # ------------------------------------------------------------------ tape feeders (outside events)
    def _feed_orders(self):
        for to in self.tape.orders:
            if to.t > self.env.now:
                yield self.env.timeout(to.t - self.env.now)
            basket = {s: q for s, q in to.basket}
            o = SimOrder(to.id, to.origin, to.t, to.point_id, basket, sum(basket.values()), to.mode, to.backup,
                         to.pick_s, to.handover_factor, planned_pick_s(self.ec.cfg, to.basket))
            self.orders[o.id] = o
            if self.standby_cfg:
                self.live_day.add(o.point, o.t)  # the forecast only ever sees attempts that already happened
            self._checkout(o)

    def _feed_restocks(self):
        for rs in self.tape.restocks:
            if rs.t > self.env.now:
                yield self.env.timeout(rs.t - self.env.now)
            self.stock.restock(rs.store_id, rs.sku, rs.qty)
            self.log("RESTOCK", store=rs.store_id, sku=rs.sku, qty=rs.qty, delayed=rs.delayed)
        if self.tape.restocks:
            self.request_dispatch()

    def _feed_weather(self):
        for t, c in self.tape.weather:
            if t > self.env.now:
                yield self.env.timeout(t - self.env.now)
            if c == self.cond and t > 0:
                continue
            worse = SEVERITY[c] > SEVERITY[self.cond]
            self.cond = c
            if t > 0:
                self.cond_version += 1
            self.log("CONDITION", condition=c, version=self.cond_version)
            if worse:  # stricter condition: re-plan the remaining time of legs in progress (never faster)
                for r in self.riders.values():
                    if r.in_leg and r.proc is not None and r.proc.is_alive:
                        r.proc.interrupt(("weather", c))

    def _picker_windows(self):
        times = sorted({t for a, b, _ in self.tape.pickers["windows"] for t in (a, b)})
        for t in times:
            if t > self.env.now:
                yield self.env.timeout(t - self.env.now)
            for s in self.stores:
                self._try_pick(s)

    def _sweeper(self):
        """Every minute: idle riders at a safe point re-check breaks / shift ends; waiting orders are retried."""
        while True:
            yield self.env.timeout(60)
            for r in sorted(self.riders.values(), key=lambda x: x.id):
                if r.status == RiderStatus.IDLE and r.proc is None:
                    self._safe_point(r, from_sweep=True)
            if self.waiting:
                self.request_dispatch()

    # ------------------------------------------------------------------ checkout (shared rules)
    def _checkout(self, o: SimOrder) -> None:
        self.log("ORDER_ATTEMPT", order=o.id, origin=o.origin, point=o.point, basket=o.basket, mode=o.mode,
                 backup=o.backup)
        prof = self.profile()
        options = []
        for s in self.stores:
            leg = self.base(prof, s, o.point)
            if leg is not None:
                options.append(StoreOption(s, self.planned(leg[0]), leg[1]))
        ranked = rank_stores(options)  # shared rule: road time, then distance, then store id
        fillable = [s for s in self.stores if not self.stock.shortfalls(s, o.basket)]
        o.stock_available = bool(fillable)
        eligible = [x for x in ranked if x.store_id in fillable]
        if not eligible:
            return self._final(o, "REFUSED_STOCK", reason="no single store can reserve the whole cart")
        store = eligible[0].store_id if self.store_policy is None else self._choose_store(o, eligible, prof)
        decision, trip = self._capacity(o, store)
        o.capacity = {"outcome": decision.outcome.value, "load": decision.load, "reasons": list(decision.reasons),
                      "quoted_eta_s": decision.quoted_eta_s, "feasible_rider": decision.feasible_rider,
                      "stress_bypass": self.ec.capacity.stress_bypass}
        if decision.outcome == cap.CapacityOutcome.REFUSED_CAPACITY:
            return self._final(o, "REFUSED_CAPACITY", reason=",".join(decision.reasons), load=decision.load,
                               quoted_eta_s=decision.quoted_eta_s)
        short = self.stock.try_reserve(store, o.id, o.basket)
        if short:  # cannot happen (checked above, single-threaded) - fail loudly if it does
            raise RuntimeError(f"reservation failed after check for {o.id}: {short}")
        self.log("STOCK_RESERVE", order=o.id, store=store, lines=o.basket)
        o.store, o.status, o.confirm_t = store, OrderStatus.CONFIRMED.value, self.env.now
        if decision.quoted_eta_s is not None:
            o.first_eta_t = self.env.now + decision.quoted_eta_s
        else:  # stress bypass without a feasible rider: shared ETA formula with the assumed rider arrival
            res = self.eta.estimate(EtaInput(now=self.dt(), order_created_at=self.dt(), picking_started_at=None,
                                             packed=False, rider_arrival_s=None, travel_to_customer_s=trip.to_customer_s,
                                             collected_at=None, handover_s=trip.handover_s))
            o.first_eta_t = (res.eta_at - self.clock.midnight).total_seconds() if res.eta_at else None
        o.features = {
            "attempt_t": o.t, "hour": int(o.t // 3600), "store": store, "condition": self.cond,
            "lines": len(o.basket), "units": o.units, "planned_travel_s": round(trip.to_customer_s, 1),
            "distance_m": round(self.base(prof, store, o.point)[1], 1), "queue_len": len(self.pick_queue[store]),
            "pickers": self.pickers(store, self.env.now), "idle_riders": len(self._idle()),
            "waiting_orders": len(self.waiting), "capacity_load": decision.load,
            "quoted_eta_s": decision.quoted_eta_s,
            # Step 5 ETA inputs (known now; recent errors from COMPLETED work only). Records only, never in the event log.
            "first_eta_s": round(o.first_eta_t - self.env.now, 1) if o.first_eta_t is not None else None,
            "soon_free_riders": sum(1 for r in self.riders.values() if r.status in (RiderStatus.BUSY, RiderStatus.RETURNING)
                                    and 0 <= r.free_at_t - self.env.now <= 600),
            "picking_now": len(self.picking[store]),
            "recent_pick_err_s": round(sum(self._pick_err) / len(self._pick_err), 1) if self._pick_err else 0.0,
            "recent_leg_ratio": round(sum(self._leg_ratio) / len(self._leg_ratio), 4) if self._leg_ratio else 1.0,
        }
        if self.eta_model is not None and o.first_eta_t is not None:  # Step 5 customer ETA: display only
            o.customer_eta_t = self.eta_model.customer_eta(o.features, self.env.now, o.first_eta_t,
                                                           self.ec.rules.handover_s(self.cond), trip.to_customer_s)
        self.log("ORDER_CONFIRMED", order=o.id, store=store, first_eta_t=round(o.first_eta_t, 3) if o.first_eta_t else None,
                 capacity=o.capacity["outcome"], load=decision.load)
        o.packed_event = self.env.event()
        self.pick_queue[store].append(o)
        self._try_pick(store)
        o.waiting_since_t = self.env.now
        self.waiting.append(o)
        self.request_dispatch()
        n = self.active_orders()
        if n > self.max_active[0]:
            self.max_active = (n, self.env.now)

    def _final(self, o: SimOrder, outcome: str, **why) -> None:
        o.outcome = o.status = outcome
        self.log("ORDER_FINAL", order=o.id, outcome=outcome, **why)

    def _pick_ready_est(self, store: str, extra: SimOrder | None = None) -> float:
        """Planning estimate of when an order joining the queue would be packed (no hidden picking times)."""
        n = max(1, self.pickers(store, self.env.now))
        now = self.env.now
        work = sum(max(0.0, self.orders[oid].planned_pick_s - (now - st)) for oid, st in self.picking[store].items())
        work += sum(q.planned_pick_s for q in self.pick_queue[store])
        free = n - self.pick_busy[store]
        wait = 0.0 if free > 0 and not self.pick_queue[store] else work / n
        return wait + (extra.planned_pick_s if extra else 0.0)

    def _capacity(self, o: SimOrder, store: str):
        """Gather the numbers; the RULE is domain.capacity.decide (shared)."""
        now, w = self.env.now, self.ec.capacity.window_s
        lim = self.ec.limits
        prof = self.profile()
        cust = self.base(prof, store, o.point)
        ret = self.return_target(o.point)
        handover = self.ec.rules.handover_s(self.cond)
        to_cust = self.planned(cust[0]) if cust else float("inf")
        ret_s = self.planned(ret.planned_s) if ret else float("inf")

        class _Trip:  # what the ETA fallback needs
            to_customer_s = to_cust
            handover_s = handover
        riders = []
        committed = 0.0
        dt_now = self.dt()
        for r in sorted(self.riders.values(), key=lambda x: x.id):
            # an absence is only known once the shift should have started (no access to hidden tape values)
            if r.ended or r.shift_end <= now or (r.absent and r.shift_start <= now):
                continue
            started = r.ledger is not None and r.status != RiderStatus.OFF_DUTY
            snap = cap.RiderSnapshot(
                rider_id=r.id, status=r.status.value if started else None, start_s=r.shift_start - now,
                end_s=r.shift_end - now, busy_until_s=r.free_at_t - now,
                break_end_s=(r.break_end_t - now) if r.break_end_t is not None else None,
                location=(r.next_free_point if r.status in (RiderStatus.BUSY, RiderStatus.RETURNING) else r.point)
                if started else r.start_store,
                work_s=r.ledger.current_work_seconds(dt_now) if started else None,
                shift_s=r.ledger.current_shift_seconds(dt_now) if started else None,
                break_after_s=r.break_after)
            win, busy = cap.rider_window(lim, w, snap)  # shared rule (also used by the live checkout)
            committed += busy
            riders.append(win)
        queued = []
        for q in self.waiting:  # accepted orders still waiting for a rider are committed work too
            qc = self.base(prof, q.store, q.point)
            qr = self.return_target(q.point)
            qt = cap.NewTrip(q.store, self._pick_remaining_est(q), self.planned(qc[0]) if qc else 0.0, handover,
                             self.planned(qr.planned_s) if qr else 0.0, qr.store_id if qr else q.store,
                             lim.caution_factor)
            queued.append(qt)
            committed += cap.clip(0.0, qt.duration_after_store_s(), w)
        trip = cap.NewTrip(store, self._pick_ready_est(store, o), to_cust, handover, ret_s,
                           ret.store_id if ret else store, lim.caution_factor)
        est_new = to_cust + handover + ret_s

        def travel(frm: str, to: str):
            leg = self.base(prof, frm, to)
            return self.planned(leg[0]) if leg else None
        return cap.decide(self.ec.capacity, riders, committed, trip, est_new, travel, queued), _Trip

    # ------------------------------------------------------------------ picking
    def _try_pick(self, store: str) -> None:
        while self.pick_busy[store] < self.pickers(store, self.env.now) and self.pick_queue[store]:
            o = self.pick_queue[store].popleft()
            self.pick_busy[store] += 1
            self.env.process(self._pick(o))

    def _pick(self, o: SimOrder):
        order_transition(o.status, OrderStatus.PICKING)
        o.status, o.pick_start_t = OrderStatus.PICKING.value, self.env.now
        self.picking[o.store][o.id] = self.env.now
        self.log("PICK_START", order=o.id, store=o.store)
        yield self.env.timeout(o.pick_s)  # hidden actual picking time revealed now
        self.picking[o.store].pop(o.id, None)
        order_transition(o.status, OrderStatus.PACKED)
        o.status, o.packed_t = OrderStatus.PACKED.value, self.env.now
        self.log("PACKED", order=o.id, store=o.store, pick_s=round(o.pick_s, 3))
        self._pick_err.append(o.pick_s - o.planned_pick_s)  # completed picking only (Step 5 ETA input)
        o.packed_event.succeed()
        self.pick_busy[o.store] -= 1
        self._try_pick(o.store)

    # ------------------------------------------------------------------ riders: shifts, breaks, status
    def _set_status(self, r: SimRider, new: RiderStatus, why: str) -> None:
        rider_transition(r.status, new)
        r.ledger = r.ledger.with_status(new, self.dt(), self.ec.limits.required_break_s)
        old, r.status = r.status, new
        self.log("RIDER_STATUS", rider=r.id, frm=old.value, to=new.value, why=why, point=r.point,
                 work_s=round(r.ledger.work_seconds, 3), shift_s=round(r.ledger.shift_seconds, 3))

    def _rider_shift(self, r: SimRider):
        if r.shift_start > self.env.now:
            yield self.env.timeout(r.shift_start - self.env.now)
        if r.absent:
            self.log("RIDER_ABSENT", rider=r.id)
            return
        r.started, r.on_t, r.point = True, self.env.now, r.start_store
        local_day = self.dt().astimezone(ZoneInfo(self.tape.timezone)).date()
        r.ledger = WorkLedger(RiderStatus.OFF_DUTY, local_day, 0.0, 0.0, self.dt())  # one shift per day
        self._set_status(r, RiderStatus.IDLE, "shift_start")
        r.idle_since_t = self.env.now
        self.log("SHIFT_START", rider=r.id, store=r.start_store, shift_end=r.shift_end)
        self._safe_point(r)
        yield self.env.timeout(max(0.0, r.shift_end - self.env.now))
        if r.status == RiderStatus.IDLE and r.proc is None:
            self._end_shift(r)

    def _end_shift(self, r: SimRider) -> None:
        if r.ended:
            return
        self._set_status(r, RiderStatus.OFF_DUTY, "shift_end")
        r.ended, r.off_t = True, self.env.now
        self.log("SHIFT_END", rider=r.id, at=round(self.env.now, 3))

    def _safe_point(self, r: SimRider, from_sweep: bool = False) -> None:
        """Rider is idle at a store (a safe point): end shift, take the shared-policy break, or be offered work."""
        now = self.env.now
        if r.ended or r.status != RiderStatus.IDLE:
            return
        if should_end_shift(self.ec.limits, r.ledger, self.dt(), self.dt(r.shift_end)):
            return self._end_shift(r)
        if break_due(self.ec.break_policy, self.ec.limits, r.ledger, self.dt(), r.break_after, self.dt(r.shift_end)):
            r.proc = self.env.process(self._break(r))
            return
        if not from_sweep:
            self.request_dispatch()

    def _break(self, r: SimRider):
        self._set_status(r, RiderStatus.ON_BREAK, "break")
        r.break_end_t = self.env.now + self.ec.limits.required_break_s
        yield self.env.timeout(self.ec.limits.required_break_s)
        r.time["break"] += self.ec.limits.required_break_s
        self._set_status(r, RiderStatus.IDLE, "break_end")
        r.break_end_t, r.proc, r.idle_since_t = None, None, self.env.now
        self._safe_point(r)

    def _idle(self) -> list[SimRider]:
        return [r for r in sorted(self.riders.values(), key=lambda x: x.id)
                if r.status == RiderStatus.IDLE and r.proc is None and not r.ended and self.env.now < r.shift_end]

    # ------------------------------------------------------------------ dispatch (policy + shared rules)
    def request_dispatch(self) -> None:
        if not self._dispatch_pending:
            self._dispatch_pending = True
            self.env.process(self._plan_cycle() if self.cycle else self._dispatch_pass())

    def _pick_remaining_est(self, o: SimOrder) -> float:
        if o.status in (OrderStatus.PACKED.value, OrderStatus.PICKED_UP.value):
            return 0.0
        if o.status == OrderStatus.PICKING.value:
            return max(0.0, o.planned_pick_s - (self.env.now - o.pick_start_t))
        return self._pick_ready_est(o.store) + o.planned_pick_s if o in self.pick_queue[o.store] else o.planned_pick_s

    def _candidates(self, idle: list[SimRider]) -> tuple[CandidateView, ...]:
        return tuple(CandidateView(r.id, self.dt(r.idle_since_t) if r.idle_since_t is not None else None,
                                   r.point, r.ledger, self.dt(r.shift_end)) for r in idle)

    def _view(self, o: SimOrder, idle: list[SimRider], candidates: tuple | None = None) -> PolicyView:
        return PolicyView(
            now=self.dt(), condition=self.cond, rules=self.ec.rules, limits=self.ec.limits,
            order=OrderView(o.id, o.store, o.point, self._pick_remaining_est(o)),
            candidates=candidates if candidates is not None else self._candidates(idle),
            leg=self.roads.leg, return_leg=self.roads.return_leg,
        )

    def _dispatch_pass(self):
        yield self.env.timeout(0)
        self._dispatch_pending = False
        queue_s = 0.0
        idle = cands = None  # no time passes inside a pass: the idle set changes only when an offer is made
        for o in list(self.waiting):
            if idle is None:
                idle = self._idle()
                cands = self._candidates(idle)
            if not idle:
                break
            t0 = wallclock.perf_counter()
            sel = self.policy.choose(self._view(o, idle, cands))
            compute = wallclock.perf_counter() - t0
            self.latency.append((self.env.now, o.id, compute, queue_s))
            queue_s += compute
            if sel.rider_id is None:
                continue
            self._assign(o, self.riders[sel.rider_id], sel)
            idle = cands = None

    def _assign(self, o: SimOrder, r: SimRider, sel) -> None:
        aid = f"A-{o.id}"
        self.book.open(aid, o.id, r.id)  # shared contract: no double booking
        self.waiting.remove(o)
        self._set_status(r, RiderStatus.BUSY, "offer")
        o.assignment, o.rider, o.offer_t = aid, r.id, self.env.now
        trip = sel.trip
        self.log("OFFER", assignment=aid, order=o.id, rider=r.id, cautious_s=round(sel.decision.cautious_trip_s, 3),
                 plan={k: getattr(trip, k) for k in ("to_store_s", "wait_at_store_s", "to_customer_s",
                                                     "handover_s", "return_s", "distance_km", "return_km")},
                 cap_kmh=trip.speed_cap_kmh, condition=self.cond)
        # simulated riders accept eligible offers; the Safety Guard is checked again on acceptance
        recheck = safety_guard.check(self.ec.limits, r.ledger, trip, self.dt(), phase="accept",
                                     available_until=self.dt(r.shift_end))
        if not recheck.allowed:
            self.book.close(aid)
            self._set_status(r, RiderStatus.IDLE, "accept_blocked")
            self.log("ACCEPT_BLOCKED", assignment=aid, reasons=list(recheck.reasons))
            o.assignment = o.rider = None
            self.waiting.appendleft(o)
            return
        assignment_transition("OFFERED", "ACCEPTED")
        self.log("ACCEPT", assignment=aid, order=o.id, rider=r.id)
        ret = self.return_target(o.point)
        r.order, r.free_at_t = o.id, self.env.now + trip.estimate_s
        r.next_free_point = ret.store_id if ret else o.store
        r.proc = self.env.process(self._trip(r, o, aid))

    # ------------------------------------------------------------------ movement (hidden travel delay)
    def _leg_values(self, a: str, b: str, depart: float, cond: str):
        return leg_values(self.ec.rules, self.ec.travel, self.tape.travel_seed, self.base, a, b, depart, cond,
                          self.dt(depart))

    def _leg(self, r: SimRider, a: str, b: str, kind: str, order: str):
        if a == b:
            return 0.0
        dep = self.env.now
        cond = self.cond
        prof, base, planned, var, total = self._leg_values(a, b, dep, cond)
        self.log("LEG_START", rider=r.id, order=order, kind=kind, frm=a, to=b, profile=prof, condition=cond,
                 base_s=base[0], planned_s=planned, variation=var, actual_s=total, dist_m=base[1])
        r.in_leg = True
        done, seg = 0.0, self.env.now
        remaining = total
        while remaining > 1e-9:
            try:
                yield self.env.timeout(remaining)
                remaining = 0.0
            except simpy.Interrupt as it:
                done += (self.env.now - seg) / total
                seg = self.env.now
                new_cond = it.cause[1]
                nprof, nbase, nplanned, nvar, ntotal = self._leg_values(a, b, dep, new_cond)
                rem_old = max(0.0, (1 - done) * total)
                rem_new = max(0.0, (1 - done) * ntotal)
                if rem_new > rem_old:  # stricter condition: longer remaining time; never speed it up
                    total, remaining = ntotal, rem_new
                else:
                    remaining = rem_old
                self.log("LEG_REPLAN", rider=r.id, order=order, kind=kind, condition=new_cond,
                         fraction_done=round(done, 6), remaining_s=round(remaining, 3),
                         base_s_new=round(nbase[0], 3), dist_m=round(base[1], 2))
        r.in_leg = False
        took = self.env.now - dep
        r.km += base[1] / 1000
        self.log("LEG_END", rider=r.id, order=order, kind=kind, took_s=took, dist_m=base[1], profile=prof)
        if planned > 0:
            self._leg_ratio.append(took / planned)  # completed legs only (Step 5 ETA input)
        return took

    def _trip(self, r: SimRider, o: SimOrder, aid: str):
        store = o.store
        took = yield from self._leg(r, r.point, store, "to_store", o.id)
        r.time["to_store"] += took
        r.point = store
        assignment_transition("ACCEPTED", "AT_STORE")
        o.at_store_t = self.env.now
        self.log("AT_STORE", assignment=aid, order=o.id, rider=r.id)
        if not o.packed_event.triggered:
            t0 = self.env.now
            yield o.packed_event
            r.time["wait"] += self.env.now - t0
        assignment_transition("AT_STORE", "COLLECTED")
        order_transition(o.status, OrderStatus.PICKED_UP)
        lines = self.stock.consume(o.id)
        o.status, o.collected_t = OrderStatus.PICKED_UP.value, self.env.now
        self.log("COLLECT", assignment=aid, order=o.id, rider=r.id, store=store, lines=lines)
        took = yield from self._leg(r, store, o.point, "to_customer", o.id)
        r.time["delivery"] += took
        r.point = o.point
        handover = self.ec.rules.handover_s(self.cond) * o.handover_factor  # hidden draw revealed now
        yield self.env.timeout(handover)
        r.time["handover"] += handover
        assignment_transition("COLLECTED", "COMPLETED")
        order_transition(o.status, OrderStatus.DELIVERED)
        o.status = o.outcome = OrderStatus.DELIVERED.value
        o.delivered_t = self.env.now
        self.book.close(aid)
        r.trips += 1
        self.log("DELIVER", assignment=aid, order=o.id, rider=r.id, handover_s=round(handover, 3),
                 from_attempt_s=round(o.delivered_t - o.t, 3))
        # baseline: ride back to the nearest store by road; eligible on arrival
        self._set_status(r, RiderStatus.RETURNING, "returning")
        target = self.return_target(o.point)
        dest = target.store_id if target else store
        r.next_free_point = dest
        took = yield from self._leg(r, o.point, dest, "return", o.id)
        r.time["return"] += took
        r.point, r.order, r.proc = dest, None, None
        self._set_status(r, RiderStatus.IDLE, "arrived_at_store")
        r.idle_since_t = self.env.now
        self._safe_point(r)


def leg_values(rules: TravelRules, travel: dict, travel_seed: int, base, a: str, b: str, depart_s: float, cond: str,
               depart_at: datetime):
    """ONE definition of a simulated ride, shared by the benchmark engine and the live replay driver.
    planned = TravelRules.adjust(base, condition, departure); the HIDDEN variation is a clipped lognormal keyed by
    (tape travel seed, origin, destination, 15-minute bucket, condition); actual = max(base, planned x variation),
    so a ride is never faster than the capped base route. `base(profile, a, b)` -> (seconds, metres)."""
    rule = rules.rule(cond)
    prof = rule.base_profile
    bl = base(prof, a, b)
    # Step 4 fix (approved 2026-11-29): no leg is planned or ridden faster than the condition's speed cap. A few very
    # short point-to-point matrix values were faster than the cap (only drop-to-drop legs, which the baseline never
    # rides). The floor uses the auditor's float tolerance, so legs already within it (every baseline leg) are unchanged.
    floor = min_leg_s(bl[1], rule.planning_speed_cap_kmh)
    planned = max(rules.adjust(bl[0], cond, depart_at), floor)
    bucket = int(depart_s // travel["bucket_s"])
    var = clipped_lognormal(stream(travel_seed, "leg", f"{a}|{b}|{bucket}|{cond}"),
                            travel["variation_sigma"], travel["variation_min"], travel["variation_max"])
    return prof, bl, planned, var, max(bl[0], planned * var, floor)


SPEED_TOL_KMH = 0.049  # just inside the auditor's float tolerance (0.05 km/h)


def min_leg_s(dist_m: float, cap_kmh: float) -> float:
    """Shortest allowed time for a leg of dist_m metres at the speed cap (shared with domain.dispatch_plan)."""
    return dist_m / 1000 / (cap_kmh + SPEED_TOL_KMH) * 3600 if dist_m > 0 else 0.0


def make_engine_config(cfg: dict, limits: SafetyLimits, rules: TravelRules) -> EngineConfig:
    c = cfg["capacity"]
    return EngineConfig(limits=limits, rules=rules, travel=cfg["travel"], cfg=cfg,
                        capacity=cap.CapacityRules(window_s=c["window_s"], accept_max=c["accept_max"],
                                                   warn_max=c["warn_max"], max_quote_s=c["max_quote_s"]))


# ====================================================================== Step 4: planning-cycle policies
def _engine_step4():
    """Methods used only by planning-cycle policies / the Step 4 store choice (the baseline never calls them)."""

    def _choose_store(self, o, eligible, prof):
        """Step 4 store choice among stores that can reserve the whole cart (shared rule in domain.store_selection)."""
        snaps = self._rider_snaps()
        handover = self.ec.rules.handover_s(self.cond)
        cands = []
        for x in eligible:
            arr = None
            for r in snaps:
                b = (0.0, 0.0) if r.location == x.store_id else self.base(prof, r.location, x.store_id)
                if b is not None:
                    a = r.free_in_s + (self.planned(b[0], t=self.env.now + r.free_in_s) if b[0] else 0.0)
                    arr = a if arr is None else min(arr, a)
            cands.append(StoreCandidate(x.store_id, x.planned_s, x.distance_m, self._pick_ready_est(x.store_id, o),
                                        arr, handover))
        return self.store_policy.rank(cands)[0].store_id

    def _rider_snaps(self):
        now = self.env.now
        window = self.smart_cfg.get("planning_window_s", 600)
        out = []
        for r in sorted(self.riders.values(), key=lambda x: x.id):
            if r.ended or r.ledger is None or r.status == RiderStatus.OFF_DUTY or now >= r.shift_end:
                continue
            if r.status == RiderStatus.IDLE and r.proc is None:
                free, loc, idle = 0.0, r.point, True
            elif r.status in (RiderStatus.BUSY, RiderStatus.RETURNING):
                left = r.free_at_t - now
                free, loc, idle = (left if left > 0 else 60.0), r.next_free_point, False  # overrunning: +1 min
            elif r.status == RiderStatus.ON_BREAK and r.break_end_t is not None:
                free, loc, idle = max(0.0, r.break_end_t - now), r.point, False
            else:
                continue
            if free > window:
                continue
            on = now - (r.on_t if r.on_t is not None else now)
            busy = sum(r.time[k] for k in ("to_store", "wait", "delivery", "handover", "return"))
            share = min(1.0, busy / on) if on > 60 else 0.5
            out.append(dpl.RiderSnap(r.id, free, loc, idle, r.ledger, self.dt(r.shift_end), share, r.break_after))
        return out

    def _order_snaps(self):
        now = self.env.now
        out = []
        for o in self.waiting:
            if o.status == OrderStatus.PACKED.value:
                ready, packed_for = 0.0, now - o.packed_t
            else:
                ready, packed_for = max(30.0, self._pick_remaining_est(o)), None  # never read the hidden finish
            out.append(dpl.OrderSnap(o.id, o.store, o.point, now - o.t, ready, packed_for,
                                     frozenset(self.excluded.get(o.id, ()))))
        return out

    def _cycle_timer(self):
        every = self.smart_cfg.get("cycle_timer_s", 5)
        while True:
            yield self.env.timeout(every)
            if self.waiting:
                self.request_dispatch()

    def _plan_cycle(self):
        from app.sim.smart_policy import PlanView
        yield self.env.timeout(0)
        self._dispatch_pending = False
        if not self.waiting:
            return
        t0 = wallclock.perf_counter()
        ctx = dpl.PlanCtx(self.dt(), self.cond, self.ec.rules, self.ec.limits, self.ec.cfg["metrics"]["service_window_s"],
                          self.roads.leg, self.roads.return_leg, self.ec.break_policy)
        res = self.policy.plan(PlanView(ctx, tuple(self._order_snaps()), tuple(self._rider_snaps()), self.env.now))
        compute = wallclock.perf_counter() - t0
        self.cycle_stats["cycles"] += 1
        self.cycle_stats["max_compute_s"] = max(self.cycle_stats["max_compute_s"], compute)
        offered = {x for off in res.offers for x in off.orders}
        for oid in res.considered:  # first decision per order (offer or recorded deliberate wait), and each offer
            if oid not in self._seen or oid in offered:
                self._seen.add(oid)
                self.latency.append((self.env.now, oid, compute, 0.0))
        for off in res.offers:
            self._assign_trip(off)

    def _assign_trip(self, off):
        r = self.riders[off.rider_id]
        os_ = [self.orders[x] for x in off.orders]
        if r.status != RiderStatus.IDLE or r.proc is not None or r.ended or any(o not in self.waiting for o in os_):
            return  # state changed inside the cycle: the next cycle plans again
        plan = off.calc.plan
        dec = safety_guard.check(self.ec.limits, r.ledger, plan, self.dt(), phase="offer",
                                 available_until=self.dt(r.shift_end))
        if not dec.allowed:
            return
        self._trip_seq = getattr(self, "_trip_seq", 0) + 1
        trip = f"T{self._trip_seq:05d}-{os_[0].id}"  # unique per offer (a re-offer after a split is a new trip)
        for o in os_:
            self.book.open(f"A-{o.id}", o.id, r.id, trip_id=trip)  # shared contract: one trip per rider
            self.waiting.remove(o)
        self._set_status(r, RiderStatus.BUSY, "offer")
        pd = {k: getattr(plan, k) for k in ("to_store_s", "wait_at_store_s", "to_customer_s", "handover_s",
                                            "return_s", "distance_km", "return_km")}
        for o in os_:
            o.assignment, o.rider, o.offer_t = f"A-{o.id}", r.id, (o.offer_t if o.offer_t is not None else self.env.now)
            self.trip_size[o.id] = len(os_)
            self.explanations[o.id] = off.explanation
            self.log("OFFER", assignment=o.assignment, order=o.id, rider=r.id, cautious_s=round(dec.cautious_trip_s, 3),
                     plan=pd, cap_kmh=plan.speed_cap_kmh, condition=self.cond, trip=trip, orders=list(off.orders),
                     store=o.store)
        recheck = safety_guard.check(self.ec.limits, r.ledger, plan, self.dt(), phase="accept",
                                     available_until=self.dt(r.shift_end))
        if not recheck.allowed:
            for o in reversed(os_):
                self.book.close(o.assignment)
                self.log("ACCEPT_BLOCKED", assignment=o.assignment, reasons=list(recheck.reasons))
                self.excluded.setdefault(o.id, set()).add(r.id)
                o.assignment = o.rider = None
                self.waiting.appendleft(o)
            self._set_status(r, RiderStatus.IDLE, "accept_blocked")
            return
        for o in os_:
            assignment_transition("OFFERED", "ACCEPTED")
            self.log("ACCEPT", assignment=o.assignment, order=o.id, rider=r.id)
        ret = self.return_target(os_[-1].point)
        r.order, r.free_at_t = os_[0].id, self.env.now + plan.estimate_s
        r.next_free_point = ret.store_id if ret else os_[0].store
        r.proc = self.env.process(self._trip_multi(r, os_, trip))

    def _unassign(self, o, reason: str) -> None:
        """Split a pair BEFORE collection: this order goes back to waiting and is planned again (safely)."""
        self.book.close(o.assignment)
        self.log("UNASSIGN", assignment=o.assignment, order=o.id, rider=o.rider, reason=reason)
        self.cycle_stats["splits"][reason] = self.cycle_stats["splits"].get(reason, 0) + 1
        o.assignment = o.rider = None
        self.trip_size[o.id] = 1
        self.waiting.appendleft(o)
        self.request_dispatch()

    def _trip_multi(self, r, orders, trip):
        env = self.env
        store = orders[0].store
        took = yield from self._leg(r, r.point, store, "to_store", orders[0].id)
        r.time["to_store"] += took
        r.point = store
        for o in orders:
            assignment_transition("ACCEPTED", "AT_STORE")
            o.at_store_t = env.now
            self.log("AT_STORE", assignment=o.assignment, order=o.id, rider=r.id)
        t0 = env.now
        if len(orders) == 2 and self.cond == "HEAVY":  # heavy rain: no batch; split before collection
            keep = orders[0] if orders[0].packed_event.triggered or not orders[1].packed_event.triggered else orders[1]
            drop = orders[1] if keep is orders[0] else orders[0]
            self._unassign(drop, "heavy_rain_before_collection")
            orders = [keep]
        if len(orders) == 2:
            pend = [o for o in orders if not o.packed_event.triggered]
            if len(pend) == 2:
                yield simpy.AnyOf(env, [o.packed_event for o in pend])
            pend = [o for o in orders if not o.packed_event.triggered]
            if pend:  # one bag is packed: wait for the other at most the hold limit
                other = pend[0]
                hold = self.smart_cfg.get("batching", {}).get("packed_hold_limit_s", 180)
                yield simpy.AnyOf(env, [other.packed_event, env.timeout(hold)])
                if not other.packed_event.triggered:
                    self._unassign(other, "bag_not_ready_within_hold_limit")
                    orders = [o for o in orders if o is not other]
        for o in orders:
            if not o.packed_event.triggered:
                yield o.packed_event
        r.time["wait"] += env.now - t0
        for o in orders:  # both bags are collected together
            assignment_transition("AT_STORE", "COLLECTED")
            order_transition(o.status, OrderStatus.PICKED_UP)
            lines = self.stock.consume(o.id)
            o.status, o.collected_t = OrderStatus.PICKED_UP.value, env.now
            self.log("COLLECT", assignment=o.assignment, order=o.id, rider=r.id, store=store, lines=lines, trip=trip)
        prev = store
        alerted = False
        for o in orders:
            if len(orders) == 2 and self.cond == "HEAVY" and not alerted:  # after collection: re-plan, never faster
                self.log("BATCH_RAIN_ALERT", trip=trip, rider=r.id, orders=[x.id for x in orders])
                self.cycle_stats["rain_alerts"] += 1
                alerted = True
            took = yield from self._leg(r, prev, o.point, "to_customer", o.id)
            r.time["delivery"] += took
            r.point = o.point
            handover = self.ec.rules.handover_s(self.cond) * o.handover_factor
            yield env.timeout(handover)
            r.time["handover"] += handover
            assignment_transition("COLLECTED", "COMPLETED")
            order_transition(o.status, OrderStatus.DELIVERED)
            o.status = o.outcome = OrderStatus.DELIVERED.value
            o.delivered_t = env.now
            self.book.close(o.assignment)
            r.trips += 1
            self.log("DELIVER", assignment=o.assignment, order=o.id, rider=r.id, handover_s=round(handover, 3),
                     from_attempt_s=round(o.delivered_t - o.t, 3))
            prev = o.point
        self._set_status(r, RiderStatus.RETURNING, "returning")
        target = self.return_target(prev)
        dest = target.store_id if target else store
        r.next_free_point = dest
        took = yield from self._leg(r, prev, dest, "return", orders[-1].id)
        r.time["return"] += took
        r.point, r.order, r.proc = dest, None, None
        self._set_status(r, RiderStatus.IDLE, "arrived_at_store")
        r.idle_since_t = env.now
        self._safe_point(r)

    def _standby_loop(self):
        """Step 5 standby advice every 5 minutes for idle riders (shared rule: domain.standby). Advice, not orders."""
        from app.domain.safety_guard import TripPlan
        from app.domain.standby import Counted, gaps, plan_moves
        c = self.forecaster.cfg["standby"]
        acc = self.standby_cfg.get("acceptance", c["acceptance"])
        while True:
            yield self.env.timeout(c["every_s"])
            now = self.env.now
            if now < self.tape.open_s or now >= self.tape.close_s:
                continue
            self.standby_stats["rounds"] += 1
            exp = self.forecaster.store_pickups(self.live_day, now)  # next 15 minutes, from past attempts only
            opt = c["orders_per_trip_heavy"] if self.cond == "HEAVY" else c["orders_per_trip"]
            counted, free = [], []
            for r in sorted(self.riders.values(), key=lambda x: x.id):
                if r.ended or r.ledger is None or r.status == RiderStatus.OFF_DUTY or now >= r.shift_end:
                    continue
                if r.status == RiderStatus.IDLE and r.proc is None:
                    counted.append(Counted(r.id, r.point, 0.0))
                    if now - self._advice_at.get(r.id, -1e18) >= c["hold_advice_s"]:  # advice changes at most every 5 min
                        free.append((r.id, r.point))
                elif r.status in (RiderStatus.BUSY, RiderStatus.RETURNING) and r.free_at_t - now <= c["window_s"]:
                    counted.append(Counted(r.id, r.next_free_point, max(0.0, r.free_at_t - now)))  # counted once
            gap = gaps({st: exp.get(st, 0.0) for st in self.stores}, counted, opt, c["window_s"], c["slice_s"])
            cap = self.ec.rules.rule(self.cond).planning_speed_cap_kmh

            def travel(a, b):
                leg = self.base(self.profile(), a, b)
                return (max(self.planned(leg[0]), min_leg_s(leg[1], cap)), leg[1]) if leg else None

            def safe(rid, st, secs, metres):
                r = self.riders[rid]
                if break_due(self.ec.break_policy, self.ec.limits, r.ledger, self.dt(), r.break_after, self.dt(r.shift_end)):
                    return False  # a break is due: the rider takes it at this safe point instead
                plan = TripPlan(distance_km=metres / 1000, to_store_s=secs, wait_at_store_s=0.0, to_customer_s=0.0,
                                handover_s=0.0, orders=0, speed_cap_kmh=cap)
                ok = safety_guard.check(self.ec.limits, r.ledger, plan, self.dt(), phase="offer",
                                        available_until=self.dt(r.shift_end)).allowed
                self.standby_stats["blocked_unsafe"] += not ok
                return ok
            for mv in plan_moves(free, gap, travel, c, safe):
                r = self.riders[mv.rider_id]
                self._advice_at[r.id] = now
                self.standby_stats["advised"] += 1
                u = stream(self.tape.travel_seed, "standby-accept", f"{r.id}|{int(now // 900)}").random()
                accepted = u < acc  # tape-seeded per rider and 15-minute block: independent of suggestion order
                self.log("STANDBY_ADVICE", rider=r.id, frm=r.point, to=mv.store, travel_s=round(mv.travel_s, 3),
                         net_benefit_s=round(mv.net_benefit_s, 1), accepted=accepted)
                if not accepted:
                    self.standby_stats["declined"] += 1  # no penalty, idle time unchanged
                    continue
                self.standby_stats["accepted"] += 1
                r.proc = self.env.process(self._standby_move(r, mv))

    def _standby_move(self, r, mv):
        """Treated like a returning rider: busy while riding, available on arrival (no mid-road position)."""
        self._set_status(r, RiderStatus.BUSY, "standby_move")
        r.free_at_t, r.next_free_point = self.env.now + mv.travel_s, mv.store
        took = yield from self._leg(r, r.point, mv.store, "standby", "-")
        r.time["standby"] += took  # work time; distance is in r.km (cost)
        self.standby_stats["moves_s"] += took
        self.standby_stats["moves_m"] += mv.distance_m
        r.point, r.proc = mv.store, None
        self._set_status(r, RiderStatus.IDLE, "standby_arrived")
        self._safe_point(r)

    for _n, _f in list(locals().items()):
        if callable(_f) and _n.startswith("_") and _n != "_n":
            setattr(Engine, _n, _f)


_engine_step4()
