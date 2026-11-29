"""Benchmark engine for ruleset v2 (Step 6): rain levels, safe capacity with later slots, closed roads, rider shortage,
stopped and paused riders, reserve riders, two-step checkout, stock-out recovery and (proposed policy only) stock
transfers and shortage priority.

`EngineV2` subclasses the v1 `Engine`; a v1 tape always runs on the v1 engine, untouched, so every v1 result still
reproduces. Everything the engine knows about the world comes from the tape at the simulated time it happens; hidden
values (shelf stock behind record errors, flood before it is reported, reply choices) are revealed only by the
matching event. Shared rules (both policies): domain.rain, domain.intake (+ domain.capacity), domain.shortage,
domain.closures, domain.recovery, Safety Guard, speed caps, breaks, shifts. Proposed policy only: its store ranking,
matching/JIT/batching (Step 4), shortage priority (dispatch_plan.wait_cost_shortage), standby advice (Step 5) and
stock transfers (domain.transfers).
"""
from __future__ import annotations

import copy
import time as wallclock
from collections import defaultdict, deque

import simpy

from app.domain import capacity as cap
from app.domain import closures as CL
from app.domain import intake as IN
from app.domain import rain as RN
from app.domain import recovery as RC
from app.domain import shortage as SH
from app.domain import transfers as TR
from app.domain import dispatch_plan as dpl
from app.domain import safety_guard
from app.domain.eta import BaselineEtaEstimator  # noqa: F401  (kept for parity with the v1 engine imports)
from app.domain.flow import StoreOption, break_due, rank_stores, should_end_shift
from app.domain.states import OrderStatus, RiderStatus, order_transition
from app.ports import EtaInput
from app.sim.engine import Engine, RoadLookup, SimOrder, SimRider, leg_values, min_leg_s
from app.sim.memory import MemoryStockLedger
from app.sim.rng import clipped_lognormal, stream
from app.sim.tape import hhmm, planned_pick_s
from app.sim.tape_v2 import disruption

AMBIENT = {"Snacks", "Beverages", "Staples", "Household", "Personal Care"}


class RiderStopped(Exception):
    """The rider stopped (tape event): no new work; bags are handled by the shared stopped-rider rule."""


class Released(Exception):
    """An uncollected order was taken away from the rider (recovery moved / cancelled it)."""


class V2Stock(MemoryStockLedger):
    """Memory ledger + Step 6 operations: several reservations per order (key per store), partial line release
    (confirmed missing), substitution lines, write-off after a recount, transfer dispatch / receipt, and the units
    physically in packed bags (for the hidden shelf count)."""

    def __init__(self, initial):
        super().__init__(initial)
        self.key_of: dict[str, str] = {}
        self.bagged: dict[str, dict] = {}  # key -> lines physically in a packed bag (not collected yet)
        self.bagged_units: dict[tuple, int] = defaultdict(int)
        self.written_off_units = 0
        self.transfer_out_units = 0
        self.transfer_in_units = 0

    def k(self, order_id) -> str:
        return self.key_of.get(str(order_id), str(order_id))

    def held(self, key: str):
        return self._res.get(key)

    def consume(self, order_id):
        key = self.k(order_id)
        self._unbag(key)
        return super().consume(key)

    def release(self, order_id):
        key = self.k(order_id)
        self._unbag(key)
        return super().release(key)

    def release_key(self, key: str):
        self._unbag(key)
        return super().release(key)

    def bag(self, key: str) -> None:
        h = self._res.get(key)
        if h is None:
            return
        store, lines = h
        self.bagged[key] = dict(lines)
        for sku, q in lines.items():
            self.bagged_units[(store, sku)] += q

    def _unbag(self, key: str) -> None:
        lines = self.bagged.pop(key, None)
        h = self._res.get(key)
        if lines and h:
            for sku, q in lines.items():
                self.bagged_units[(h[0], sku)] -= q

    def release_lines(self, key: str, lines: dict) -> dict:
        h = self._res.get(key)
        if h is None:
            return {}
        store, held = h
        out = {}
        for sku, q in sorted(lines.items()):
            take = min(q, held.get(sku, 0))
            if take <= 0:
                continue
            self._stock[(store, sku)][1] -= take
            held[sku] -= take
            if held[sku] == 0:
                del held[sku]
            out[sku] = take
        if not held:
            self._res.pop(key, None)
        return out

    def add_lines(self, key: str, store: str, lines: dict) -> dict:
        h = self._res.get(key)
        if h is not None and h[0] != store:
            raise ValueError("a reservation key belongs to one store")
        short = self.shortfalls(store, lines)
        if short:
            return short
        for sku in sorted(lines):
            self._stock.setdefault((store, sku), [0, 0])[1] += lines[sku]
        if h is None:
            self._res[key] = (store, dict(lines))
        else:
            for sku, q in lines.items():
                h[1][sku] = h[1].get(sku, 0) + q
        return {}

    def write_off(self, store: str, sku: str, qty: int) -> int:
        row = self._stock.setdefault((store, sku), [0, 0])
        q = max(0, min(qty, row[0] - row[1]))  # never below what is still reserved
        row[0] -= q
        self.written_off_units += q
        return q

    def holders(self, store: str, sku: str) -> list[tuple[str, int]]:
        return [(k, ln[sku]) for k, (st, ln) in self._res.items() if st == store and ln.get(sku, 0) > 0]

    def dispatch_transfer(self, key: str) -> dict:
        lines = super().consume(key)
        q = sum(lines.values())
        self.consumed_units -= q
        self.transfer_out_units += q
        return lines

    def receive_transfer(self, store: str, sku: str, qty: int) -> None:
        super().restock(store, sku, qty)
        self.restocked_units -= qty
        self.transfer_in_units += qty


class RouteGuard:
    """May a NEW route a->b be used under the closure state? Pure data (sections, public point coordinates, the
    current closure state); no reference to the engine. Cached per closure version."""

    def __init__(self, sections: dict, points: dict, margin_m: float, matrix_versions: frozenset = frozenset()):
        self.sections, self.points, self.margin = sections, points, margin_m
        self.matrix_versions = matrix_versions  # closure versions with built, identity-checked matrices
        self.state = CL.ClosureState()
        self._cache: dict = {}

    def matrix_version(self) -> int | None:
        v = self.state.closure_version
        return v if v and v in self.matrix_versions else None

    def ok(self, profile: str, a: str, b: str, leg) -> bool:
        if not self.state.closed:
            return True
        k = (self.state.version, a, b, profile)
        if k not in self._cache:
            self._cache[k] = CL.check_leg(self.state, self.sections, self.points.get(a), self.points.get(b),
                                          leg[1] if leg else None, self.margin, self.matrix_version()).ok
        return self._cache[k]


class ClosureAwareRoads(RoadLookup):
    """The ONLY routing access a policy gets in v2: like v1, but a leg that cannot be proved to avoid every known
    closed section is reported as having no usable road data (None). Never falls back to open-road data."""
    __slots__ = ("_guard", "_cms")

    def __init__(self, matrix, stores, guard: RouteGuard, closure_matrices: dict | None = None):
        super().__init__(matrix, stores)
        self._guard, self._cms = guard, closure_matrices or {}

    def raw(self, profile: str, a: str, b: str):
        """Road values of the route that would be used: the closure set's own matrix when one is built (its routes
        avoid every closed section), otherwise the open-road matrix (used only after the proof above)."""
        v = self._guard.matrix_version()
        if v is not None:
            if a == b:
                return (0.0, 0.0)
            k = (v, profile, a, b)
            if k not in self._cache:
                self._cache[k] = self._cms[v].pair(profile, a, b)
            return self._cache[k]
        return RoadLookup.leg(self, profile, a, b)

    def leg(self, profile: str, a: str, b: str):
        if a == b:
            return (0.0, 0.0)
        raw = self.raw(profile, a, b)
        if raw is None or not self._guard.ok(profile, a, b, raw):
            return None
        return raw


class EngineV2(Engine):
    def __init__(self, tape, ec, matrix, policy, rules2: dict, points: dict, proposed: bool, transfers_on: bool,
                 products: dict | None = None, closure_matrices: dict | None = None):
        super().__init__(tape, ec, matrix, policy)
        self.r2, self.points, self.proposed = rules2, points, proposed
        self.stock = V2Stock(tape.initial_stock)
        self.rain_rules = RN.RainRules.from_config(rules2["rain"])
        self.rain = RN.RainState()
        self.short_rules = SH.ShortageRules.from_config(rules2["shortage"])
        self.short = SH.ShortageState()
        self.intake_rules = IN.IntakeRules.from_config(rules2["capacity"])
        cms = closure_matrices or {}
        self.guard = RouteGuard(CL.sections_from_config(rules2["closures"]), points,
                                float(rules2["closures"]["proof_margin_m"]), frozenset(cms))
        self.roads = ClosureAwareRoads(matrix, self.stores, self.guard, cms)
        self.beh = disruption(tape, "customer_behaviour") or {"seed": 0, "no_reply_share": 0.15,
                                                             "confirm_hold_abandon_share": 0.0, "reply_delay_s": [15, 100],
                                                             "split_consent_share": 0.6, "duplicate_consent_share": 0.7,
                                                             "later_time_consent_share": 0.3, "later_slot_take_share": 0.5}
        se = disruption(tape, "stock_error")
        self.phantom: dict[tuple, int] = {(s, k): q for s, k, q in (se["items"] if se else [])}
        self.tape_orders = {o.id: o for o in tape.orders}
        self.products = products or {}
        self.ambient = set(rules2["transfers"].get("ambient_categories", sorted(AMBIENT)))
        self.transfers_on = transfers_on and proposed
        self.paused_until: dict[str, float] = {}
        self.pause_pending: dict[str, float] = {}
        self.stopped: set[str] = set()
        self.stop_pending: set[str] = set()
        self.no_more_work: set[str] = set()
        self.store_critical: dict[str, bool] = {s: False for s in self.stores}
        self.reserve_pool = list((disruption(tape, "reserve_pool") or {}).get("riders", []))
        self.reserve_requested: list[str] = []
        self.sku_demand: deque = deque()  # (t, store, sku, qty) of confirmed lines (planner-visible)
        self.transfers: list[dict] = []
        self.vehicle = {"at": self.stores[0], "busy": False, "km": 0.0}
        self._split_seq = 0
        self._move_seq = 0
        self._tr_seq = 0
        self.v2 = {"levels": {"rain": [], "shortage": []}, "deferred": 0, "paused_intake": 0, "later_slot_declined": 0,
                   "held_legs": 0, "shelter_s": 0.0, "shelter_events": 0, "stops": {"before_collection": 0,
                   "after_collection": 0, "idle": 0}, "duplicates": 0, "bags_written_off": 0, "recovery": defaultdict(int),
                   "replies": defaultdict(int), "recounts": 0, "written_off_units": 0, "reserve_arrived": 0,
                   "reserve_requested": 0, "rain_pauses": 0, "closure_holds": 0, "operator_tasks": 0,
                   "hold_expired": 0, "active_when_changed": [], "response": [], "rain_rider_s": 0.0,
                   "priority_orders": 0}
        self._last_cap = None

    # ------------------------------------------------------------------ helpers
    def log(self, _type: str, **data) -> None:
        """v2 changes baskets and reservations after they were logged (recovery), so every event keeps a COPY of
        its dict / list values (v1 never mutates them, so its log is unchanged)."""
        Engine.log(self, _type, **{k: copy.deepcopy(v) if isinstance(v, (dict, list)) else v for k, v in data.items()})

    def _draw(self, oid: str, purpose: str) -> float:
        return stream(self.beh["seed"], purpose, oid).random()

    def _unavailable(self, r: SimRider) -> bool:
        return r.id in self.stopped or self.paused_until.get(r.id, -1.0) > self.env.now

    def _idle(self):
        if not self.rain.new_trips_allowed:
            return []  # SEVERE: no new trips anywhere in the zone (both policies)
        return [r for r in Engine._idle(self) if not self._unavailable(r) and r.id not in self.no_more_work]

    def _rider_snaps(self):
        return [s for s in Engine._rider_snaps(self)
                if not self._unavailable(self.riders[s.id]) and s.id not in self.no_more_work]

    def _leg_values(self, a, b, depart, cond):
        return leg_values(self.ec.rules, self.ec.travel, self.tape.travel_seed, self.roads.raw, a, b, depart, cond,
                          self.dt(depart))

    def _respond(self, what: str, detected_t: float, **kw) -> None:
        self.v2["response"].append({"event": what, "detected_t": round(detected_t, 1), "t": round(self.env.now, 1), **kw})

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        env = self.env
        self.log("RULESET", ruleset="v2", rules_version=self.r2["ruleset_version"], proposed=self.proposed,
                 transfers=self.transfers_on, sections={k: [list(p) for p in v.points]
                                                         for k, v in self.guard.sections.items()},
                 closure_matrices=sorted(self.guard.matrix_versions))
        env.process(self._shortage_loop())
        env.process(self._closure_events())
        env.process(self._rider_events())
        if self.transfers_on:
            env.process(self._transfers_loop())
        super().run()

    def _finish(self) -> None:
        for o in list(self.orders.values()):
            if getattr(o, "parent", None) is not None or o.outcome not in (None, "DELIVERED"):
                continue
            dup = getattr(o, "duplicate_child", None)
            if dup is not None and o.outcome is None:
                ch = self.orders[dup]
                if ch.outcome == "DELIVERED":
                    o.outcome = "DELIVERED"
                    o.delivered_t = ch.delivered_t
                    o.status = "DELIVERED"
                    self.log("ORDER_FINAL", order=o.id, outcome="DELIVERED", via="duplicate", shipment=dup)
        super()._finish()

    # ------------------------------------------------------------------ weather -> rain level (shared)
    def _feed_weather(self):
        w = disruption(self.tape, "weather_mm")
        readings = w["readings"] if w else [[0, 0.0]]
        every = int((w or {}).get("every_s", 60))
        stale = (disruption(self.tape, "weather_stale") or {}).get("windows", [])
        fc = {int(t): p for t, p in (disruption(self.tape, "rain_forecast") or {}).get("items", [])}
        self.log("CONDITION", condition=self.cond, version=self.cond_version)
        self.log("RAIN_LEVEL", level=self.rain.level, frm=None, reasons=["start of day"], stale=False, version=1)
        t = 0
        idx = 0
        mm = 0.0
        while t < self.tape.hard_stop_s:
            if t > self.env.now:
                yield self.env.timeout(t - self.env.now)
            while idx < len(readings) and readings[idx][0] <= t:
                mm = float(readings[idx][1])
                idx += 1
            old = self.rain
            if any(a <= t < b for a, b in stale):
                self.rain = RN.on_tick(self.rain_rules, self.rain, t)
            else:
                self.rain = RN.on_reading(self.rain_rules, self.rain, t, mm)
            if t in fc:
                self.rain = RN.on_forecast(self.rain_rules, self.rain, fc[t], self.rain_rules.prepare_horizon_s)
            self._after_rain(old)
            t += every

    def _after_rain(self, old: RN.RainState) -> None:
        s = self.rain
        if s.prepare != old.prepare:
            self.log("RAIN_PREPARE", on=s.prepare, reasons=list(s.reasons))
        if s.stale != old.stale:
            self.log("WEATHER_STALE", stale=s.stale)
            if s.stale:
                self.v2["operator_tasks"] += 1
        if s.level == old.level:
            return
        self.log("RAIN_LEVEL", level=s.level, frm=old.level, reasons=list(s.reasons), stale=s.stale, version=s.version)
        self.v2["levels"]["rain"].append([round(self.env.now, 1), s.level])
        self._respond("rain_level", self.env.now, level=s.level)
        c = self.rain_rules.travel_for(s.level)
        worse = RN.RANK[s.level] > RN.RANK[old.level]
        if c != self.cond:
            self.cond = c
            self.cond_version += 1
            self.log("CONDITION", condition=c, version=self.cond_version)
        for r in sorted(self.riders.values(), key=lambda x: x.id):
            if not (r.in_leg and r.proc is not None and r.proc.is_alive):
                continue
            if s.level == "SEVERE" and old.level != "SEVERE":
                self.v2["active_when_changed"].append({"t": round(self.env.now, 1), "rider": r.id, "change": "severe"})
                r.proc.interrupt(("shelter", "severe"))
            elif worse:
                r.proc.interrupt(("weather", c))  # stricter: re-plan the remaining time, never faster
        if old.level == "SEVERE" or not worse:
            self.request_dispatch()  # recovery: waiting orders are re-planned (deadline / waiting time)

    # ------------------------------------------------------------------ closures (shared)
    def _closure_events(self):
        ops = self.r2["operator"]
        items = []
        for d in self.tape.disruptions:
            if d.get("type") == "closure":
                items.append((d["flood_t"], 0, "flood", d["section"]))
                items.append((d["report"]["t"], 1, "report", d["section"]))
                items.append((d["report"]["t"] + ops["road_report_check_s"], 2, "check", d["section"]))
                items.append((d["clear_t"], 3, "clear", d["section"]))
            elif d.get("type") == "road_report":
                items.append((d["t"], 1, "report", d["section"]))
                items.append((d["t"] + ops["road_report_check_s"], 2, "check", d["section"]))
        world_flooded: set[str] = set()
        q = sorted(items)
        while q:
            t, _, kind, sid = q.pop(0)
            if t > self.env.now:
                yield self.env.timeout(t - self.env.now)
            g = self.guard
            if kind == "flood":
                world_flooded.add(sid)
                self.log("WORLD_FLOOD", section=sid, hidden=True)
                continue
            before = g.state.closure_version
            if kind == "report":
                g.state = CL.on_rider_report(g.state, sid, t)
                self.log("CLOSURE_KNOWN", section=sid, reason="rider report", closure_version=g.state.closure_version,
                         closed=sorted(g.state.closed))
            elif kind == "check":
                g.state = CL.on_operator_check(g.state, sid, t, blocked=sid in world_flooded)
                self.log("CLOSURE_CHECKED", section=sid, blocked=sid in world_flooded,
                         closure_version=g.state.closure_version, closed=sorted(g.state.closed))
            elif kind == "clear":
                world_flooded.discard(sid)
                if sid in g.state.closed:
                    g.state = CL.on_world_clear(g.state, sid, t)
                    self.log("CLOSURE_CLEAR_SEEN", section=sid)
                    q.append((t + ops["closure_confirm_s"], 4, "reopen", sid))
                    q.sort()
            elif kind == "reopen":
                g.state, ok = CL.on_operator_reopen(g.state, sid, t)
                self.log("CLOSURE_OPEN" if ok else "CLOSURE_REOPEN_REFUSED", section=sid,
                         closure_version=g.state.closure_version, closed=sorted(g.state.closed))
            if g.state.closure_version != before:
                self._respond("closure", t, section=sid, closed=sorted(g.state.closed))
                for r in sorted(self.riders.values(), key=lambda x: x.id):  # active trips crossing a newly closed road
                    leg = getattr(r, "leg_now", None)
                    if r.in_leg and leg and r.proc is not None and r.proc.is_alive and \
                            not self._leg_ok(leg[0], leg[1], leg[2]):
                        self.v2["active_when_changed"].append({"t": round(t, 1), "rider": r.id, "change": "closure"})
                        r.proc.interrupt(("shelter", "closure"))
                self.request_dispatch()

    def _leg_ok(self, profile: str, a: str, b: str) -> bool:
        raw = self.roads.raw(profile, a, b)
        return raw is not None and self.guard.ok(profile, a, b, raw)

    # ------------------------------------------------------------------ riders: stops, pauses, reserves (shared)
    def _rider_events(self):
        items = []
        for d in self.tape.disruptions:
            if d.get("type") == "rider_stop":
                items += [(t, "stop", rid, None) for t, rid in d["items"]]
            elif d.get("type") == "rider_pause":
                items += [(t, "pause", rid, dur) for t, rid, dur in d["items"]]
        for t, kind, rid, dur in sorted(items):
            if t > self.env.now:
                yield self.env.timeout(t - self.env.now)
            r = self.riders.get(rid)
            if r is None or not r.started or r.ended:
                self.log("RIDER_EVENT_IGNORED", rider=rid, kind=kind, reason="not on duty")
                continue
            if kind == "pause":
                self.pause_pending[rid] = float(dur)
                self.log("RIDER_PAUSE_REQUEST", rider=rid, duration_s=dur)
                if r.status == RiderStatus.IDLE and r.proc is None:
                    self._safe_point(r)
                continue
            self.log("RIDER_STOP_EVENT", rider=rid, status=r.status.value, collected=self._carrying(r))
            self._respond("rider_stop", t, rider=rid)
            if r.proc is not None and r.proc.is_alive and r.status in (RiderStatus.BUSY, RiderStatus.RETURNING):
                r.proc.interrupt(("stop",))
            elif r.status == RiderStatus.ON_BREAK:
                self.stop_pending.add(rid)  # stops at the end of the break (a safe point)
            else:
                self.v2["stops"]["idle"] += 1
                self._stop_rider(r)

    def _carrying(self, r: SimRider) -> bool:
        return any(o.rider == r.id and o.status == OrderStatus.PICKED_UP.value and o.outcome is None
                   for o in self.orders.values())

    def _stop_rider(self, r: SimRider) -> None:
        if r.ended:
            return
        r.in_leg = False
        self.stopped.add(r.id)
        self._set_status(r, RiderStatus.OFF_DUTY, "rider_stopped")
        r.ended, r.off_t, r.proc, r.order = True, self.env.now, None, None
        self.log("RIDER_STOPPED", rider=r.id)
        self.request_dispatch()

    def _safe_point(self, r: SimRider, from_sweep: bool = False) -> None:
        if r.ended or r.status != RiderStatus.IDLE:
            return
        if r.id in self.stop_pending:
            self.stop_pending.discard(r.id)
            self.v2["stops"]["idle"] += 1
            return self._stop_rider(r)
        if r.id in self.no_more_work:
            return self._end_shift(r)
        if r.id in self.pause_pending and r.proc is None:
            dur = self.pause_pending.pop(r.id)
            self.paused_until[r.id] = self.env.now + dur
            self.v2["rain_pauses"] += 1
            self.log("RIDER_PAUSED", rider=r.id, until=round(self.env.now + dur, 1), why="rain (rider choice, no penalty)")
            self.env.process(self._pause_end(r, dur))
            return
        if self._unavailable(r):
            return
        Engine._safe_point(self, r, from_sweep)

    def _pause_end(self, r, dur):
        yield self.env.timeout(dur)
        self.log("RIDER_PAUSE_END", rider=r.id)
        if r.status == RiderStatus.IDLE and r.proc is None:
            self._safe_point(r)

    def _request_reserves(self, n: int) -> None:
        free = [x for x in self.reserve_pool if x not in self.reserve_requested][:n]
        if not free:
            return
        self.reserve_requested += free
        self.v2["reserve_requested"] += len(free)
        self.log("RESERVE_REQUESTED", riders=free, arrive_in_s=self.r2["shortage"]["reserve_arrival_s"])
        self.env.process(self._reserve_arrival(free))

    def _reserve_arrival(self, ids):
        c = self.r2["shortage"]
        yield self.env.timeout(c["reserve_arrival_s"])
        now = self.env.now
        need = sorted(self.stores, key=lambda s: (-sum(1 for o in self.waiting if o.store == s), s))
        for k, rid in enumerate(ids):
            end = min(now + c["reserve_shift_s"], self.tape.close_s + 1800)
            sr = SimRider(rid, now, end, need[k % len(need)], end - now + 3600, -1, False)
            sr.time["shelter"] = 0.0
            sr.reserve = True
            self.riders[rid] = sr
            self.v2["reserve_arrived"] += 1
            self.log("RESERVE_ARRIVED", rider=rid, store=sr.start_store, shift_end=round(end, 1))
            self.env.process(self._rider_shift(sr))

    # ------------------------------------------------------------------ shortage level (shared)
    def _rider_windows(self):
        now, w, lim = self.env.now, self.ec.capacity.window_s, self.ec.limits
        dt_now = self.dt()
        riders, committed = [], 0.0
        for r in sorted(self.riders.values(), key=lambda x: x.id):
            if r.ended or r.shift_end <= now or (r.absent and r.shift_start <= now) or self._unavailable(r):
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
            win, busy = cap.rider_window(lim, w, snap)
            committed += busy
            riders.append(win)
        return riders, committed

    def _queued(self, prof, handover):
        lim = self.ec.limits
        out, extra = [], 0.0
        for q in self.waiting:
            qc = self.base(prof, q.store, q.point)
            qr = self.return_target(q.point)
            qt = cap.NewTrip(q.store, self._pick_remaining_est(q), self.planned(qc[0]) if qc else 0.0, handover,
                             self.planned(qr.planned_s) if qr else 0.0, qr.store_id if qr else q.store,
                             lim.caution_factor)
            out.append(qt)
            extra += cap.clip(0.0, qt.duration_after_store_s(), self.ec.capacity.window_s)
        return out, extra

    def _shortage_loop(self):
        c = self.r2["shortage"]
        plan_break = {r.id: r.shift_start + r.planned_break_after_s for r in self.tape.riders}
        roster = [(r.id, r.shift_start, r.shift_end) for r in self.tape.riders]
        while True:
            yield self.env.timeout(c["check_every_s"])
            now = self.env.now
            if now < self.tape.open_s or now >= self.tape.close_s:
                continue
            w = self.ec.capacity.window_s
            riders, committed = self._rider_windows()
            prof = self.profile()
            handover = self.ec.rules.handover_s(self.cond)
            queued, extra = self._queued(prof, handover)
            queued = queued[:100]  # bounded check size (the load above still counts every waiting order)
            safe = cap.available_seconds(riders, w)
            planned = SH.planned_rider_seconds(roster, now, w, self.ec.limits.required_break_s, plan_break.get)
            load = None if safe <= 0 else (committed + extra) / safe
            packed_wait = max((now - o.packed_t for o in self.waiting if o.status == OrderStatus.PACKED.value
                               and o.packed_t is not None), default=0.0)

            def travel(frm, to):
                leg = self.base(prof, frm, to)
                return self.planned(leg[0]) if leg else None
            ok_any = False
            for s in self.stores:
                trip = cap.NewTrip(s, 300.0, 600.0, handover, 600.0, s, self.ec.limits.caution_factor)
                rid, eta = cap.earliest_feasible(riders, trip, travel, queued)
                ok = rid is not None and eta is not None and eta <= self.ec.capacity.max_quote_s
                self.store_critical[s] = not ok
                ok_any = ok_any or ok
            old = self.short
            self.short = SH.step(self.short_rules, self.short, now, SH.ShortageInputs(safe, planned, load, packed_wait, ok_any))
            if self.rain.level in ("HEAVY", "SEVERE"):  # rain pay: on-duty rider time in heavy / severe rain
                self.v2["rain_rider_s"] += 60.0 * sum(1 for r in self.riders.values() if r.started and not r.ended)
            if self.short.level != old.level:
                self.log("SHORTAGE_LEVEL", level=self.short.level, frm=old.level, reasons=list(self.short.reasons),
                         ratio=self.short.ratio, load=None if load is None else round(load, 4))
                self.v2["levels"]["shortage"].append([round(now, 1), self.short.level])
                self._respond("shortage_level", now, level=self.short.level)
            if SH.RANK[self.short.level] >= SH.RANK["WATCH"] and self.reserve_pool:
                outstanding = len(self.reserve_requested) - self.v2["reserve_arrived"]
                if outstanding <= 0:
                    self._request_reserves(int(c["reserve_request_batch"]))
            if SH.RANK[self.short.level] >= SH.RANK["SHORTAGE"] and self.short.level != old.level:
                self.request_dispatch()  # replan uncommitted work

    # ------------------------------------------------------------------ capacity + intake (shared)
    def _capacity(self, o: SimOrder, store: str):
        now, w = self.env.now, self.ec.capacity.window_s
        lim = self.ec.limits
        prof = self.profile()
        cust = self.base(prof, store, o.point)
        ret = self.return_target(o.point)
        handover = self.ec.rules.handover_s(self.cond)
        to_cust = self.planned(cust[0]) if cust else float("inf")
        ret_s = self.planned(ret.planned_s) if ret else float("inf")

        class _Trip:
            to_customer_s = to_cust
            handover_s = handover
        riders, committed = self._rider_windows()
        queued, extra = self._queued(prof, handover)
        committed += extra
        trip = cap.NewTrip(store, self._pick_ready_est(store, o), to_cust, handover, ret_s,
                           ret.store_id if ret else store, lim.caution_factor)
        est_new = to_cust + handover + ret_s

        def travel(frm: str, to: str):
            leg = self.base(prof, frm, to)
            return self.planned(leg[0]) if leg else None
        d = cap.decide(self.ec.capacity, riders, committed, trip, est_new, travel, queued)
        self._last_cap = (riders, committed, est_new if est_new != float("inf") else w)
        return d, _Trip

    def _intake(self, store: str, decision) -> IN.IntakeDecision:
        riders, committed, est_new = self._last_cap
        slots = IN.slot_loads(self.intake_rules, riders, committed, est_new, self.ec.capacity.window_s)
        return IN.decide(self.intake_rules, decision, self.rain.level, self.short.level, self.store_critical.get(store, False),
                         slots, self.short_rules.shortage_intake_max_load)

    def _trip_passes(self, o: SimOrder, store: str) -> tuple[bool, float | None]:
        if not self.rain.new_trips_allowed or self.store_critical.get(store, False):
            return False, None
        d, _ = self._capacity(o, store)
        if d.outcome == cap.CapacityOutcome.REFUSED_CAPACITY:
            return False, d.quoted_eta_s
        return d.quoted_eta_s is not None and d.quoted_eta_s <= self.ec.capacity.max_quote_s, d.quoted_eta_s

    # ------------------------------------------------------------------ checkout (two-step, shared rules)
    def _checkout(self, o: SimOrder) -> None:
        self.log("ORDER_ATTEMPT", order=o.id, origin=o.origin, point=o.point, basket=o.basket, mode=o.mode,
                 backup=o.backup)
        prof = self.profile()
        options = []
        for s in self.stores:
            leg = self.base(prof, s, o.point)  # closure-aware: a route that cannot be proved safe is not used
            if leg is not None:
                options.append(StoreOption(s, self.planned(leg[0]), leg[1]))
        ranked = rank_stores(options)
        fillable = [s for s in self.stores if not self.stock.shortfalls(s, o.basket)]
        o.stock_available = bool(fillable)
        eligible = [x for x in ranked if x.store_id in fillable]
        if not eligible:
            if not fillable:
                return self._final(o, "REFUSED_STOCK", reason="no single store can reserve the whole cart")
            return self._final(o, "REFUSED_CAPACITY", reason="no_route_avoiding_closed_roads")
        store = eligible[0].store_id if self.store_policy is None else self._choose_store(o, eligible, prof)
        decision, trip = self._capacity(o, store)
        intake = self._intake(store, decision)
        o.capacity = {"outcome": decision.outcome.value, "load": decision.load, "reasons": list(intake.reasons),
                      "quoted_eta_s": decision.quoted_eta_s, "feasible_rider": decision.feasible_rider,
                      "stress_bypass": self.ec.capacity.stress_bypass, "intake": intake.outcome,
                      "rain_level": self.rain.level, "shortage_level": self.short.level}
        if not intake.accepted:
            if intake.outcome == "LATER_SLOT":
                if self._draw(o.id, "later-slot") < self.beh["later_slot_take_share"]:
                    self.v2["deferred"] += 1
                    o.deferred_slot_t = self.env.now + intake.later_slot_start_s
                    return self._final(o, "DEFERRED", reason=",".join(intake.reasons), later_slot_t=round(o.deferred_slot_t, 1),
                                       slot_load=intake.later_slot_load, unconfirmed=True)
                self.v2["later_slot_declined"] += 1
                return self._final(o, "REFUSED_CAPACITY", reason=",".join(intake.reasons) + ",later_slot_declined",
                                   load=decision.load, quoted_eta_s=decision.quoted_eta_s)
            self.v2["paused_intake"] += 1
            return self._final(o, "REFUSED_CAPACITY", reason=",".join(intake.reasons), load=decision.load,
                               quoted_eta_s=decision.quoted_eta_s, paused=True)
        short = self.stock.try_reserve(store, o.id, o.basket)  # step 1: hold (all or nothing)
        if short:
            raise RuntimeError(f"reservation failed after check for {o.id}: {short}")
        self.log("STOCK_RESERVE", order=o.id, store=store, lines=o.basket, hold=True)
        o.store, o.status = store, OrderStatus.HELD.value
        if self._draw(o.id, "hold-abandon") < self.beh["confirm_hold_abandon_share"]:
            self.env.process(self._hold_expiry(o))  # the customer never confirms: released after 5 minutes
            return
        self._confirm(o, store, decision, trip, prof)

    def _hold_expiry(self, o: SimOrder):
        yield self.env.timeout(self.r2["checkout"]["hold_s"])
        if o.status != OrderStatus.HELD.value:
            return
        lines = self.stock.release(o.id)
        self.log("STOCK_RELEASE", order=o.id, key=o.id, store=o.store, lines=lines, reason="hold_expired")
        self.v2["hold_expired"] += 1
        self._final(o, "CANCELLED", reason="hold_expired_not_confirmed")

    def _confirm(self, o: SimOrder, store: str, decision, trip, prof) -> None:
        order_transition(o.status, OrderStatus.CONFIRMED)
        o.status, o.confirm_t = OrderStatus.CONFIRMED.value, self.env.now
        if decision.quoted_eta_s is not None:
            o.first_eta_t = self.env.now + decision.quoted_eta_s
        else:
            res = self.eta.estimate(EtaInput(now=self.dt(), order_created_at=self.dt(), picking_started_at=None,
                                             packed=False, rider_arrival_s=None, travel_to_customer_s=trip.to_customer_s,
                                             collected_at=None, handover_s=trip.handover_s))
            o.first_eta_t = (res.eta_at - self.clock.midnight).total_seconds() if res.eta_at else None
        leg = self.base(prof, store, o.point)
        o.features = {
            "attempt_t": o.t, "hour": int(o.t // 3600), "store": store, "condition": self.cond,
            "lines": len(o.basket), "units": o.units, "planned_travel_s": round(trip.to_customer_s, 1),
            "distance_m": round(leg[1], 1) if leg else None, "queue_len": len(self.pick_queue[store]),
            "pickers": self.pickers(store, self.env.now), "idle_riders": len(self._idle()),
            "waiting_orders": len(self.waiting), "capacity_load": decision.load, "quoted_eta_s": decision.quoted_eta_s,
            "first_eta_s": round(o.first_eta_t - self.env.now, 1) if o.first_eta_t is not None else None,
            "soon_free_riders": sum(1 for r in self.riders.values() if r.status in (RiderStatus.BUSY, RiderStatus.RETURNING)
                                    and 0 <= r.free_at_t - self.env.now <= 600),
            "picking_now": len(self.picking[store]),
            "recent_pick_err_s": round(sum(self._pick_err) / len(self._pick_err), 1) if self._pick_err else 0.0,
            "recent_leg_ratio": round(sum(self._leg_ratio) / len(self._leg_ratio), 4) if self._leg_ratio else 1.0,
            "rain_level": self.rain.level, "shortage_level": self.short.level,
        }
        if self.eta_model is not None and o.first_eta_t is not None:  # display only, never used by any check
            o.customer_eta_t = self.eta_model.customer_eta(o.features, self.env.now, o.first_eta_t,
                                                           self.ec.rules.handover_s(self.cond), trip.to_customer_s)
        self.log("ORDER_CONFIRMED", order=o.id, store=store, first_eta_t=round(o.first_eta_t, 3) if o.first_eta_t else None,
                 capacity=o.capacity["outcome"], load=decision.load, intake=o.capacity.get("intake"))
        for sku, q in o.basket.items():
            self.sku_demand.append((self.env.now, store, sku, q))
        self._enqueue(o, store)
        n = self.active_orders()
        if n > self.max_active[0]:
            self.max_active = (n, self.env.now)

    def _enqueue(self, o: SimOrder, store: str) -> None:
        o.packed_event = self.env.event()
        self.pick_queue[store].append(o)
        self._try_pick(store)
        if o.waiting_since_t is None:
            o.waiting_since_t = self.env.now
        if o not in self.waiting and o.assignment is None:
            self.waiting.append(o)
        self.request_dispatch()

    # ------------------------------------------------------------------ picking + stock-out recovery (shared)
    def _shelf(self, store: str, sku: str) -> int:
        """HIDDEN physical shelf count: record - phantom units - units already in packed bags."""
        ln = self.stock.line(store, sku)
        return ln.on_hand - self.phantom.get((store, sku), 0) - self.stock.bagged_units[(store, sku)]

    def _pick(self, o: SimOrder):
        order_transition(o.status, OrderStatus.PICKING)
        o.status, o.pick_start_t = OrderStatus.PICKING.value, self.env.now
        store = o.store
        self.picking[store][o.id] = self.env.now
        self.log("PICK_START", order=o.id, store=store)
        picker = {"held": True}

        def free_picker():
            if picker["held"]:
                picker["held"] = False
                self.picking[store].pop(o.id, None)
                self.pick_busy[store] -= 1
                self._try_pick(store)
        yield self.env.timeout(o.pick_s)
        if o.outcome is not None or o.status != OrderStatus.PICKING.value:  # cancelled meanwhile
            return free_picker()
        key = self.stock.k(o.id)
        held = (self.stock.held(key) or (store, {}))[1]
        known = dict(getattr(o, "known_missing", {}) or {})
        new_missing = {}
        for sku, q in sorted(held.items()):
            sh = self._shelf(store, sku)
            if sh < q:
                new_missing[sku] = q - max(0, sh)
        if new_missing:
            self.log("SHELF_CHECK", order=o.id, store=store, lines=new_missing)
            yield self.env.timeout(self.r2["recovery"]["shelf_check_s"])
            self._confirm_missing(o, store, key, new_missing)
        missing = {k: known.get(k, 0) + new_missing.get(k, 0) for k in set(known) | set(new_missing)}
        o.known_missing = {}
        if missing:
            res = yield from self._recover(o, store, missing, free_picker)
            if res != "packed":
                return free_picker()
            if o.outcome is not None:
                return free_picker()
        self.picking[store].pop(o.id, None)
        order_transition(o.status, OrderStatus.PACKED)
        o.status, o.packed_t = OrderStatus.PACKED.value, self.env.now
        self.stock.bag(self.stock.k(o.id))
        self.log("PACKED", order=o.id, store=store, pick_s=round(self.env.now - o.pick_start_t, 3))
        self._pick_err.append(o.pick_s - o.planned_pick_s)
        o.packed_event.succeed()
        if picker["held"]:
            picker["held"] = False
            self.pick_busy[store] -= 1
            self._try_pick(store)

    def _confirm_missing(self, o, store, key, missing: dict) -> None:
        """Shelf check confirmed: release the missing units from this order (confirmed missing), block the line by a
        recount (record set to what is really there), and recheck the other orders holding it."""
        rel = self.stock.release_lines(key, missing)
        self.log("STOCK_RELEASE", order=o.id, key=key, store=store, lines=rel, reason="confirmed_missing")
        for sku in sorted(missing):
            p = self.phantom.pop((store, sku), 0)
            if p <= 0:
                continue
            ln = self.stock.line(store, sku)
            excess = ln.reserved - (ln.on_hand - p)
            def newest(h):
                ox = self.orders.get(h[0].split("@")[0])
                return (-(ox.confirm_t if ox is not None and ox.confirm_t is not None else ox.t if ox is not None else 0.0), h[0])
            for hk, q in sorted(self.stock.holders(store, sku), key=newest):  # newest first
                if excess <= 0:
                    break
                if hk in self.stock.bagged or hk.startswith("TR-"):
                    continue
                oid = hk.split("@")[0]
                other = self.orders.get(oid)
                if other is None or other.status not in (OrderStatus.CONFIRMED.value, OrderStatus.PICKING.value,
                                                         OrderStatus.HELD.value):
                    continue
                take = min(excess, q)
                got = self.stock.release_lines(hk, {sku: take})
                other.known_missing = {**(getattr(other, "known_missing", {}) or {}),
                                       sku: (getattr(other, "known_missing", {}) or {}).get(sku, 0) + got.get(sku, 0)}
                self.log("STOCK_RELEASE", order=oid, key=hk, store=store, lines=got, reason="recount_recheck")
                excess -= got.get(sku, 0)
            w = self.stock.write_off(store, sku, p)
            if w < p:
                self.phantom[(store, sku)] = p - w
            self.v2["recounts"] += 1
            self.v2["written_off_units"] += w
            self.log("STOCK_RECOUNT", store=store, sku=sku, written_off=w, found_by=o.id)
            self._respond("stock_error_found", self.env.now, store=store, sku=sku)

    def _other_stores(self, o, basket, exclude: str) -> list[StoreOption]:
        prof = self.profile()
        opts = []
        for s in self.stores:
            if s == exclude or self.stock.shortfalls(s, basket):
                continue
            leg = self.base(prof, s, o.point)
            if leg is not None:
                opts.append(StoreOption(s, self.planned(leg[0]), leg[1]))
        ranked = rank_stores(opts)
        if self.store_policy is not None and ranked:  # proposed: its own store ranking
            first = self._choose_store(o, ranked, prof)
            ranked = sorted(ranked, key=lambda x: (x.store_id != first,))
        return ranked

    def _situation(self, o, store, missing) -> RC.Situation:
        tape_o = self.tape_orders.get(o.id.split(".")[0])
        subs = dict(tape_o.substitutes) if (tape_o and o.mode == RC.SUBSTITUTE) else {}
        sub_av = {}
        for sku in missing:
            sub = subs.get(sku)
            if sub:
                ln = self.stock.line(store, sub)
                sub_av[sub] = max(0, min(ln.available, self._shelf(store, sub)))
        whole = dict(o.basket)
        others = []
        for x in self._other_stores(o, whole, store):
            ok, eta = self._trip_passes(o, x.store_id)
            others.append(RC.StoreOption(x.store_id, ok, eta))
        split = None
        if not others and self.r2["recovery"]["two_store_split"]:
            for x in self._other_stores(o, missing, store):
                ok, eta = self._trip_passes(o, x.store_id)
                split = RC.SplitOption(x.store_id, dict(missing), ok, eta)
                break
        rest_ok = self.rain.new_trips_allowed or o.assignment is not None
        return RC.Situation(o.mode, o.backup, dict(o.basket), dict(missing), subs, sub_av, tuple(others), split, rest_ok)

    def _reply(self, o, options: list) -> tuple[str | None, float]:
        r = stream(self.beh["seed"], "reply", o.id)
        silent = r.random() < self.beh["no_reply_share"]
        lo, hi = self.beh["reply_delay_s"]
        delay = lo + r.random() * (hi - lo)
        if r.random() < 0.1:
            delay = self.r2["recovery"]["ask_timeout_s"] + 10 + r.random() * 80  # a late reply (must be ignored)
        u = r.random()
        if RC.MOVE in options and u < 0.5:
            choice = RC.MOVE
        elif RC.SPLIT in options and u < self.beh["split_consent_share"]:
            choice = RC.SPLIT
        elif RC.SEND_REST in options and u < 0.8:
            choice = RC.SEND_REST
        else:
            choice = RC.CANCEL
        return (None if silent else choice), delay

    def _ask(self, o, asked: RC.Plan, kind: str):
        """Show the valid options for up to the timeout; the first of (reply, timeout) wins; late/duplicate replies
        are logged and change nothing (ReplyBox)."""
        timeout = self.r2["recovery"]["ask_timeout_s"] if kind == "options" else self.r2["recovery"]["consent_timeout_s"]
        box = RC.ReplyBox(self.env.now + timeout)
        reply, delay = self._reply(o, asked.detail.get("options", [RC.HOLD_LATER, RC.CANCEL]))
        if kind == "later":
            reply = "YES" if self._draw(o.id, "later-time") < self.beh["later_time_consent_share"] and reply else None
        self.log("CUSTOMER_ASKED", order=o.id, kind=kind, options=asked.detail.get("options"), timeout_s=timeout)
        if reply is not None and delay <= timeout:
            yield self.env.timeout(delay)
            box.reply(self.env.now, reply)
            box.reply(self.env.now + 1e-6, reply)  # a duplicate reply: harmless
            self.v2["replies"]["reply"] += 1
            self.log("CUSTOMER_REPLY", order=o.id, choice=reply, accepted=True)
        else:
            yield self.env.timeout(timeout)
            box.timeout(self.env.now)
            self.v2["replies"]["timeout"] += 1
            self.log("CUSTOMER_REPLY_TIMEOUT", order=o.id, default=asked.detail.get("default"))
            if reply is not None:
                self.v2["replies"]["late_ignored"] += 1
                self.env.process(self._late_reply(o, box, delay - timeout, reply))
        return box.choice

    def _late_reply(self, o, box, after, choice):
        yield self.env.timeout(max(0.0, after))
        box.reply(self.env.now, choice)
        self.log("CUSTOMER_REPLY", order=o.id, choice=choice, accepted=False, reason="after the timeout: ignored")

    def _recover(self, o, store, missing, free_picker):
        sit = self._situation(o, store, missing)
        plan = RC.plan(sit)
        self.log("RECOVERY_PLAN", order=o.id, store=store, missing=missing, action=plan.action, reasons=list(plan.reasons))
        if plan.action == "ASK":
            free_picker()  # the bag is set aside; the picker carries on with other orders
            choice = yield from self._ask(o, plan, "options")
            sit = self._situation(o, store, missing)  # stock and capacity may have changed meanwhile
            if choice == RC.MOVE and not any(x.passes for x in sit.other_stores):
                choice = None
            if choice == RC.SPLIT and not (sit.split and sit.split.passes):
                choice = None
            plan = RC.resolve(sit, plan, choice)
        if plan.action == RC.HOLD_LATER:
            free_picker()
            yes = yield from self._ask(o, RC.Plan("ASK", {"options": ["YES", RC.CANCEL], "default": RC.CANCEL}), "later")
            plan = RC.Plan("DEFER" if yes == "YES" else RC.CANCEL, {}, "customer reply" if yes else "timeout backup",
                           ("later time",))
        self.v2["recovery"][plan.action] += 1
        return (yield from self._apply(o, store, plan, missing))

    def _apply(self, o, store, plan: RC.Plan, missing):
        key = self.stock.k(o.id)
        if plan.action == RC.SUBSTITUTE:
            lines = {plan.detail["lines"][k]: q for k, q in missing.items()}
            short = self.stock.add_lines(key, store, lines)
            if short:  # lost the race for the substitute: follow the saved backup
                plan = RC._rest_or_cancel(RC.Situation(o.mode, o.backup, o.basket, missing, {}, {}), o.backup or RC.CANCEL,
                                          "saved choice", "substitute no longer available")
            else:
                self.log("STOCK_RESERVE", order=o.id, key=key, store=store, lines=lines, substitute=True)
                self.log("SUBSTITUTED", order=o.id, lines=plan.detail["lines"], consent=plan.consent)
                for k, q in missing.items():
                    o.basket[k] = o.basket.get(k, 0) - q
                    if o.basket[k] <= 0:
                        del o.basket[k]
                for k, q in lines.items():
                    o.basket[k] = o.basket.get(k, 0) + q
                o.substituted = True
                yield self.env.timeout(self.ec.cfg["stores"]["pick_per_line_s"] * len(lines))
                return "packed"
        if plan.action == RC.MOVE:
            to = plan.detail["store_id"]
            self._move_seq += 1
            new_key = f"{o.id}@{to}#{self._move_seq}"
            short = self.stock.try_reserve(to, new_key, dict(o.basket))  # reserve there BEFORE releasing here
            if short:
                plan = RC.Plan(RC.CANCEL if (o.backup or o.mode) == RC.CANCEL else RC.SEND_REST, {}, "saved choice",
                               ("target store lost the stock",))
                if plan.action == RC.SEND_REST:
                    return (yield from self._apply(o, store, plan, missing))
            else:
                self.log("STOCK_RESERVE", order=o.id, key=new_key, store=to, lines=dict(o.basket), move=True)
                rel = self.stock.release_key(key)
                self.log("STOCK_RELEASE", order=o.id, key=key, store=store, lines=rel, reason="moved_to_other_store")
                self.stock.key_of[o.id] = new_key
                self.log("RECOVERY_MOVE", order=o.id, frm=store, to=to, consent=plan.consent)
                o.moved = getattr(o, "moved", 0) + 1
                o.status = OrderStatus.CONFIRMED.value
                o.store = to
                if o.assignment is not None:
                    self._take_back(o, "order_moved")
                self._enqueue(o, to)
                return "moved"
        if plan.action == RC.SPLIT:
            to = plan.detail["store_id"]
            lines = {k: int(v) for k, v in plan.detail["lines"].items()}
            child = self._new_shipment(o, to, lines, "split", plan.consent)
            if child is None:
                plan = RC.Plan(RC.SEND_REST, {}, "saved choice", ("split store lost the stock",))
            else:
                for k, q in lines.items():
                    o.basket[k] = o.basket.get(k, 0) - q
                    if o.basket[k] <= 0:
                        del o.basket[k]
                return "packed"
        if plan.action == RC.SEND_REST:
            for k, q in missing.items():
                o.basket[k] = o.basket.get(k, 0) - q
                if o.basket[k] <= 0:
                    del o.basket[k]
            if o.basket:
                o.partial = True
                self.log("RECOVERY_SEND_REST", order=o.id, dropped=missing, consent=plan.consent)
                return "packed"
            plan = RC.Plan(RC.CANCEL, {}, plan.consent, ("nothing left to send",))
        if plan.action == RC.HOLD_LATER:
            yes = yield from self._ask(o, RC.Plan("ASK", {"options": ["YES", RC.CANCEL], "default": RC.CANCEL}), "later")
            plan = RC.Plan("DEFER" if yes == "YES" else RC.CANCEL, {}, "customer reply" if yes else "timeout backup")
        if plan.action in (RC.CANCEL, "DEFER"):
            self._cancel(o, "stock_out_" + ("deferred_later_time" if plan.action == "DEFER" else "cancelled"),
                         outcome="DEFERRED" if plan.action == "DEFER" else "CANCELLED")
            return "cancelled"
        return "packed"

    def _cancel(self, o, reason: str, outcome: str = "CANCELLED") -> None:
        lines = self.stock.release(o.id)
        if lines:
            self.log("STOCK_RELEASE", order=o.id, key=self.stock.k(o.id), store=o.store, lines=lines, reason=reason)
        if o in self.waiting:
            self.waiting.remove(o)
        if o in self.pick_queue.get(o.store, ()):
            self.pick_queue[o.store].remove(o)
        if o.assignment is not None:
            self._take_back(o, reason)
        o.status = OrderStatus.CANCELLED.value
        self._final(o, outcome, reason=reason)

    def _take_back(self, o, reason: str) -> None:
        """Take an UNCOLLECTED order away from its rider. Never redirect a rider who carries a bag."""
        r = self.riders.get(o.rider)
        self.book.close(o.assignment)
        self.log("UNASSIGN", assignment=o.assignment, order=o.id, rider=o.rider, reason=reason)
        o.assignment = o.rider = None
        if r is not None and r.proc is not None and r.proc.is_alive and not self._carrying(r):
            r.proc.interrupt(("release",))  # any other uncollected order of this trip goes back to waiting too

    def _new_shipment(self, parent, store, lines, kind, consent):
        self._split_seq += 1
        cid = f"{parent.id}.{'S' if kind == 'split' else 'D'}{self._split_seq}"
        short = self.stock.try_reserve(store, cid, lines)
        if short:
            return None
        rs = stream(self.tape.travel_seed, "shipment", cid)
        st = self.ec.cfg["stores"]
        tr = self.ec.cfg["travel"]
        basket = sorted([k, q] for k, q in lines.items())
        pp = planned_pick_s(self.ec.cfg, basket)
        pick = pp * clipped_lognormal(rs, st["pick_variation_sigma"], st["pick_variation_min"], st["pick_variation_max"])
        hand = clipped_lognormal(rs, tr["handover_sigma"], tr["handover_min_factor"], tr["handover_max_factor"])
        c = SimOrder(cid, kind, self.env.now, parent.point, dict(lines), sum(lines.values()), parent.mode, parent.backup,
                     pick, hand, pp)
        c.parent = parent.id
        c.store = store
        c.status = OrderStatus.CONFIRMED.value
        c.confirm_t = self.env.now
        c.stock_available = True
        self.orders[cid] = c
        if kind == "split":
            parent.split_children = getattr(parent, "split_children", []) + [cid]
        else:
            parent.duplicate_child = cid
        d, _ = self._capacity(c, store)
        c.first_eta_t = self.env.now + d.quoted_eta_s if d.quoted_eta_s is not None else None
        self.log("STOCK_RESERVE", order=cid, key=cid, store=store, lines=dict(lines), shipment=True)
        self.log("SHIPMENT_CREATED", order=cid, parent=parent.id, kind=kind, store=store, lines=dict(lines),
                 consent=consent, operator_approved=kind == "duplicate")
        self._enqueue(c, store)
        return c

    # ------------------------------------------------------------------ trips: stop / release / shelter (shared)
    def _trip(self, r, o, aid):
        try:
            yield from Engine._trip(self, r, o, aid)
        except RiderStopped:
            self._after_stop(r)
        except (Released, simpy.Interrupt) as e:
            self._after_interrupt(r, e)

    def _trip_multi(self, r, orders, trip):
        try:
            yield from Engine._trip_multi(self, r, orders, trip)
        except RiderStopped:
            self._after_stop(r)
        except (Released, simpy.Interrupt) as e:
            self._after_interrupt(r, e)

    def _standby_move(self, r, mv):
        if not self.rain.new_trips_allowed:  # no standby moves in severe rain
            return
        try:
            yield from Engine._standby_move(self, r, mv)
        except RiderStopped:
            self._after_stop(r)
        except (Released, simpy.Interrupt) as e:
            self._after_interrupt(r, e)

    def _after_interrupt(self, r, e) -> None:
        cause = e.cause if isinstance(e, simpy.Interrupt) else ("release",)
        if cause and cause[0] == "stop":
            return self._after_stop(r)
        self._release_rider(r, "order_taken_back")

    def _release_rider(self, r, reason: str) -> None:
        for o in sorted(self.orders.values(), key=lambda x: x.id):
            if o.rider == r.id and o.outcome is None and o.status != OrderStatus.PICKED_UP.value:
                self.book.close(o.assignment)
                self.log("UNASSIGN", assignment=o.assignment, order=o.id, rider=r.id, reason=reason)
                o.assignment = o.rider = None
                if o.status != OrderStatus.CANCELLED.value and o not in self.waiting:
                    self.waiting.appendleft(o)
        r.in_leg = False
        r.order, r.proc = None, None
        if r.status in (RiderStatus.BUSY, RiderStatus.RETURNING):
            self._set_status(r, RiderStatus.IDLE, reason)
        r.idle_since_t = self.env.now
        self._safe_point(r)
        self.request_dispatch()

    def _after_stop(self, r) -> None:
        carried = []
        for o in sorted(self.orders.values(), key=lambda x: x.id):
            if o.rider != r.id or o.outcome is not None:
                continue
            if o.status == OrderStatus.PICKED_UP.value:
                self.book.close(o.assignment)
                self.log("BAG_WITH_STOPPED_RIDER", order=o.id, rider=r.id)
                carried.append(o)
            else:
                self.book.close(o.assignment)
                self.log("UNASSIGN", assignment=o.assignment, order=o.id, rider=r.id, reason="rider_stopped")
                o.assignment = o.rider = None
                if o not in self.waiting:
                    self.waiting.appendleft(o)
        self.v2["stops"]["after_collection" if carried else "before_collection"] += 1
        self._stop_rider(r)
        for o in carried:
            self.env.process(self._operator_bag(o))

    def _operator_bag(self, o):
        yield self.env.timeout(self.r2["stopped_rider"]["operator_check_s"])
        self.v2["bags_written_off"] += 1
        self.log("OPERATOR_CHECK", order=o.id, bag="tracked; not delivered by another rider (written off)")
        consent = self._draw(o.id, "duplicate-consent") < self.beh["duplicate_consent_share"]
        self.log("CUSTOMER_REPLY", order=o.id, choice="DUPLICATE" if consent else "CANCEL", accepted=True, kind="duplicate")
        if consent:
            for x in self._other_stores(o, dict(o.basket), exclude=""):
                ok, _ = self._trip_passes(o, x.store_id)
                if ok and self._new_shipment(o, x.store_id, dict(o.basket), "duplicate", "customer reply") is not None:
                    self.v2["duplicates"] += 1
                    return
        o.status = OrderStatus.CANCELLED.value
        self._final(o, "CANCELLED", reason="rider_stopped_bag_lost_customer_told")

    def _leg(self, r, a, b, kind, order):
        if a == b:
            return 0.0
        if r.id in self.stop_pending:
            self.stop_pending.discard(r.id)
            raise RiderStopped()
        yield from self._hold(r, lambda: self.rain.level != "SEVERE" and self._leg_ok(self.profile(), a, b),
                              f"{kind} {a}->{b}", order)
        dep = self.env.now
        cond = self.cond
        prof, base, planned, var, total = self._leg_values(a, b, dep, cond)
        self.log("LEG_START", rider=r.id, order=order, kind=kind, frm=a, to=b, profile=prof, condition=cond,
                 base_s=base[0], planned_s=planned, variation=var, actual_s=total, dist_m=base[1],
                 rain_level=self.rain.level, closure_matrix=self.guard.matrix_version())
        r.in_leg, r.leg_now = True, (prof, a, b)
        done, seg, remaining = 0.0, self.env.now, total
        phase, shelter_at, sheltered, release = "ride", None, 0.0, False
        while True:
            try:
                if phase == "shelter":
                    t0 = self.env.now
                    yield self.env.timeout(60)
                    sheltered += self.env.now - t0
                    yield from self._maybe_shelter_break(r)
                    if self.rain.level != "SEVERE" and self._leg_ok(prof, a, b):
                        _, _, _, _, ntotal = self._leg_values(a, b, dep, self.cond)
                        if ntotal > total:
                            total = ntotal
                        remaining = max(0.0, (1 - done) * total)
                        phase, seg = "ride", self.env.now
                        self.log("LEG_RESUME", rider=r.id, order=order, kind=kind, remaining_s=round(remaining, 3),
                                 sheltered_s=round(sheltered, 1))
                    continue
                if remaining <= 1e-9:
                    break
                step = remaining if shelter_at is None else max(0.0, min(remaining, shelter_at - self.env.now))
                seg = self.env.now
                yield self.env.timeout(step)
                done += step / total if total > 0 else 1.0
                remaining = max(0.0, remaining - step)
                if shelter_at is not None and remaining > 1e-9:
                    phase, shelter_at = "shelter", None
                    self.v2["shelter_events"] += 1
                    self.log("SHELTER", rider=r.id, order=order, kind=kind, fraction_done=round(done, 6))
            except simpy.Interrupt as it:
                if phase == "ride":
                    el = self.env.now - seg
                    done += el / total if total > 0 else 0.0
                    remaining = max(0.0, (1 - done) * total)
                cause = it.cause
                if cause[0] == "stop":
                    r.in_leg = False
                    r.km += base[1] / 1000 * min(1.0, done)
                    self.log("LEG_ABORT", rider=r.id, order=order, kind=kind, fraction_done=round(done, 6), why="rider stopped")
                    raise RiderStopped()
                if cause[0] == "release":
                    release = True
                    continue
                if cause[0] == "shelter" and phase == "ride":
                    lo, hi = self.r2["shelter"]["reach_min_s"], self.r2["shelter"]["reach_max_s"]
                    reach = lo + stream(self.tape.travel_seed, "shelter", f"{r.id}|{int(self.env.now)}").random() * (hi - lo)
                    shelter_at = self.env.now + reach  # keeps riding (never faster) until a safe sheltered spot
                    self.log("SEEK_SHELTER", rider=r.id, order=order, kind=kind, why=cause[1], reach_s=round(reach, 1))
                    continue
                if cause[0] == "weather" and phase == "ride":
                    nprof, nbase, nplanned, nvar, ntotal = self._leg_values(a, b, dep, cause[1])
                    rem_new = max(0.0, (1 - done) * ntotal)
                    if rem_new > remaining:
                        total, remaining = ntotal, rem_new
                    self.log("LEG_REPLAN", rider=r.id, order=order, kind=kind, condition=cause[1],
                             fraction_done=round(done, 6), remaining_s=round(remaining, 3),
                             base_s_new=round(nbase[0], 3), dist_m=round(base[1], 2))
        r.in_leg, r.leg_now = False, None
        took = self.env.now - dep
        r.km += base[1] / 1000
        r.time["shelter"] = r.time.get("shelter", 0.0) + sheltered
        self.v2["shelter_s"] += sheltered
        self.log("LEG_END", rider=r.id, order=order, kind=kind, took_s=took, dist_m=base[1], profile=prof,
                 sheltered_s=round(sheltered, 1))
        if planned > 0 and sheltered == 0:
            self._leg_ratio.append(took / planned)
        if release:
            r.point = b
            raise Released()
        return took - sheltered

    def _hold(self, r, ok, what: str, order):
        """Before an active trip's next leg: wait at the current (safe) point while the leg is not allowed (SEVERE
        rain, or a closed road it cannot be proved to avoid). Shelter waiting is paid work."""
        if ok():
            return
        self.v2["held_legs"] += 1
        t0 = self.env.now
        self.log("LEG_HELD", rider=r.id, order=order, leg=what, level=self.rain.level,
                 closed=sorted(self.guard.state.closed))
        while not ok():
            try:
                yield self.env.timeout(60)
                yield from self._maybe_shelter_break(r)
            except simpy.Interrupt as it:
                if it.cause[0] == "stop":
                    raise RiderStopped()
                if it.cause[0] == "release":
                    raise Released()
        waited = self.env.now - t0
        r.time["shelter"] = r.time.get("shelter", 0.0) + waited
        self.v2["shelter_s"] += waited
        self.log("LEG_RELEASED", rider=r.id, order=order, leg=what, waited_s=round(waited, 1))

    def _maybe_shelter_break(self, r):
        """While sheltering: if the continuous-work limit would be crossed, the required break is taken in the
        shelter (breaks kept); the operator gets a task and the rider gets no new work after this trip."""
        lim = self.ec.limits
        if r.ledger is None or r.status == RiderStatus.ON_BREAK:
            return
        if r.ledger.current_shift_seconds(self.dt()) >= lim.max_shift_s - 300 and r.id not in self.no_more_work:
            self.no_more_work.add(r.id)
            self.v2["operator_tasks"] += 1
            self.log("OPERATOR_TASK", rider=r.id, task="shift limit while sheltering: no new work after this trip")
        if r.ledger.current_work_seconds(self.dt()) < lim.max_continuous_work_s - 300:
            return
        prev = r.status
        self.no_more_work.add(r.id)
        self.v2["operator_tasks"] += 1
        self.log("OPERATOR_TASK", rider=r.id, task="work limit while sheltering: break taken, no new work after this trip")
        self._set_status(r, RiderStatus.ON_BREAK, "shelter_break")
        r.break_end_t = self.env.now + lim.required_break_s
        try:
            yield self.env.timeout(lim.required_break_s)
        finally:
            r.time["break"] += self.env.now - (r.break_end_t - lim.required_break_s)
            r.break_end_t = None
            if not r.ended and r.status == RiderStatus.ON_BREAK:
                self._set_status(r, prev, "shelter_break_end")

    # ------------------------------------------------------------------ offers: route log for the auditor
    def _assign(self, o, r, sel) -> None:
        frm = r.point
        Engine._assign(self, o, r, sel)
        if o.assignment is not None:
            self._log_route(r.id, frm, [o])

    def _assign_trip(self, off):
        r = self.riders[off.rider_id]
        frm = r.point
        Engine._assign_trip(self, off)
        os_ = [self.orders[x] for x in off.orders]
        if all(o.assignment is not None and o.rider == r.id for o in os_):
            self._log_route(r.id, frm, os_)
            if SH.RANK[self.short.level] >= SH.RANK["SHORTAGE"]:
                self.v2["priority_orders"] += len(os_)

    def _log_route(self, rid, frm, os_) -> None:
        prof = self.profile()
        legs, prev = [], frm
        for p in [os_[0].store] + [o.point for o in os_]:
            if p != prev:
                raw = self.roads.raw(prof, prev, p)
                legs.append([prev, p, raw[1] if raw else None])
            prev = p
        ret = self.return_target(os_[-1].point)
        if ret is not None:
            raw = self.roads.raw(prof, prev, ret.store_id)
            legs.append([prev, ret.store_id, raw[1] if raw else None])
        self.log("OFFER_ROUTE", rider=rid, orders=[o.id for o in os_], profile=prof, legs=legs,
                 rain_level=self.rain.level, closure_version=self.guard.state.closure_version,
                 closure_matrix=self.guard.matrix_version())

    # ------------------------------------------------------------------ planning cycle (proposed): severe + shortage
    def _plan_cycle(self):
        from app.sim.smart_policy import PlanView
        yield self.env.timeout(0)
        self._dispatch_pending = False
        if not self.waiting or not self.rain.new_trips_allowed:
            return
        t0 = wallclock.perf_counter()
        ctx = dpl.PlanCtx(self.dt(), self.cond, self.ec.rules, self.ec.limits, self.ec.cfg["metrics"]["service_window_s"],
                          self.roads.leg, self.roads.return_leg, self.ec.break_policy,
                          shortage=self.short.level if (self.proposed and getattr(self.policy, "shortage_priority", True))
                          else "NORMAL")
        res = self.policy.plan(PlanView(ctx, tuple(self._order_snaps()), tuple(self._rider_snaps()), self.env.now))
        compute = wallclock.perf_counter() - t0
        self.cycle_stats["cycles"] += 1
        self.cycle_stats["max_compute_s"] = max(self.cycle_stats["max_compute_s"], compute)
        offered = {x for off in res.offers for x in off.orders}
        for oid in res.considered:
            if oid not in self._seen or oid in offered:
                self._seen.add(oid)
                self.latency.append((self.env.now, oid, compute, 0.0))
        for off in res.offers:
            self._assign_trip(off)

    def _standby_loop(self):
        """Step 5 standby advice under v2: none in SEVERE rain; paused / stopped riders are not advised."""
        from app.domain.safety_guard import TripPlan
        from app.domain.standby import Counted, gaps, plan_moves
        c = self.forecaster.cfg["standby"]
        acc = self.standby_cfg.get("acceptance", c["acceptance"])
        while True:
            yield self.env.timeout(c["every_s"])
            now = self.env.now
            if now < self.tape.open_s or now >= self.tape.close_s or not self.rain.new_trips_allowed:
                continue
            self.standby_stats["rounds"] += 1
            exp = self.forecaster.store_pickups(self.live_day, now)
            opt = c["orders_per_trip_heavy"] if self.cond == "HEAVY" else c["orders_per_trip"]
            counted, free = [], []
            for r in sorted(self.riders.values(), key=lambda x: x.id):
                if r.ended or r.ledger is None or r.status == RiderStatus.OFF_DUTY or now >= r.shift_end or self._unavailable(r):
                    continue
                if r.status == RiderStatus.IDLE and r.proc is None:
                    counted.append(Counted(r.id, r.point, 0.0))
                    if now - self._advice_at.get(r.id, -1e18) >= c["hold_advice_s"] and r.id not in self.no_more_work:
                        free.append((r.id, r.point))
                elif r.status in (RiderStatus.BUSY, RiderStatus.RETURNING) and r.free_at_t - now <= c["window_s"]:
                    counted.append(Counted(r.id, r.next_free_point, max(0.0, r.free_at_t - now)))
            gap = gaps({st: exp.get(st, 0.0) for st in self.stores}, counted, opt, c["window_s"], c["slice_s"])
            capk = self.ec.rules.rule(self.cond).planning_speed_cap_kmh

            def travel(a, b):
                leg = self.base(self.profile(), a, b)
                return (max(self.planned(leg[0]), min_leg_s(leg[1], capk)), leg[1]) if leg else None

            def safe(rid, st, secs, metres):
                r = self.riders[rid]
                if break_due(self.ec.break_policy, self.ec.limits, r.ledger, self.dt(), r.break_after, self.dt(r.shift_end)):
                    return False
                plan = TripPlan(distance_km=metres / 1000, to_store_s=secs, wait_at_store_s=0.0, to_customer_s=0.0,
                                handover_s=0.0, orders=0, speed_cap_kmh=capk)
                ok = safety_guard.check(self.ec.limits, r.ledger, plan, self.dt(), phase="offer",
                                        available_until=self.dt(r.shift_end)).allowed
                self.standby_stats["blocked_unsafe"] += not ok
                return ok
            for mv in plan_moves(free, gap, travel, c, safe):
                r = self.riders[mv.rider_id]
                self._advice_at[r.id] = now
                self.standby_stats["advised"] += 1
                u = stream(self.tape.travel_seed, "standby-accept", f"{r.id}|{int(now // 900)}").random()
                accepted = u < acc
                self.log("STANDBY_ADVICE", rider=r.id, frm=r.point, to=mv.store, travel_s=round(mv.travel_s, 3),
                         net_benefit_s=round(mv.net_benefit_s, 1), accepted=accepted)
                if not accepted:
                    self.standby_stats["declined"] += 1
                    continue
                self.standby_stats["accepted"] += 1
                r.proc = self.env.process(self._standby_move(r, mv))

    # ------------------------------------------------------------------ stock transfers (proposed only)
    def _transfer_positions(self) -> dict:
        c = self.r2["transfers"]
        now = self.env.now
        while self.sku_demand and self.sku_demand[0][0] < now - 3600:
            self.sku_demand.popleft()
        rate: dict = defaultdict(float)
        for _, st, sku, q in self.sku_demand:
            rate[(st, sku)] += q / 3600.0
        skus = sorted({k[1] for k in rate if self.products.get(k[1], "Staples") in self.ambient})
        restock_times = sorted(hhmm(t) for t, _ in self.ec.cfg["stock"]["restocks"])
        nxt = next((t for t in restock_times if t > now), None)
        incoming = defaultdict(int)
        for tr in self.transfers:
            if tr["state"] in ("APPROVED", "RESERVED", "IN_TRANSIT"):
                incoming[(tr["to"], tr["sku"])] += tr["qty"]
        out = {}
        for st in self.stores:
            for sku in skus:
                ln = self.stock.line(st, sku)
                horizon = (nxt if nxt is not None else self.tape.close_s) - now
                rr = rate.get((st, sku), 0.0)
                out[(st, sku)] = TR.SkuPosition(st, sku, ln.available, incoming[(st, sku)], rr * max(0.0, horizon), rr,
                                                int(c["safety_stock_units"]), (nxt - now) if nxt is not None else None)
        return out

    def _transfers_loop(self):
        c = self.r2["transfers"]
        costs = TR.TransferCosts(c["approval_s"], c["packing_s"], c["vehicle_wait_s"], c["shelving_s"],
                                 c["handling_cost_inr"], c["vehicle_cost_per_km_inr"], c["lost_order_value_inr"])
        while True:
            yield self.env.timeout(c["every_s"])
            now = self.env.now
            if now < self.tape.open_s or now >= self.tape.close_s or self.vehicle["busy"]:
                continue
            if not self.rain.new_trips_allowed:
                self.log("TRANSFER_SKIPPED", why="severe rain: no stock transfers")
                continue
            prof = self.profile()

            def travel(frm, to):
                leg = self.base(prof, frm, to)
                if leg is None:
                    return None
                pos = self.base(prof, self.vehicle["at"], frm) if self.vehicle["at"] != frm else (0.0, 0.0)
                if pos is None:
                    return None
                return (self.planned(pos[0]) + self.planned(leg[0]), pos[1] + leg[1])
            props = TR.plan(self._transfer_positions(), travel, costs, int(c["vehicle_capacity_units"]), int(c["pack_size"]))
            if props:
                self.env.process(self._transfer(props[0], costs))

    def _transfer(self, p: TR.Proposal, costs: TR.TransferCosts):
        self._tr_seq += 1
        tid = f"TR-{self._tr_seq:04d}"
        tr = {"id": tid, "sku": p.sku, "frm": p.frm, "to": p.to, "qty": p.qty, "state": "SUGGESTED",
              "suggested_t": self.env.now, "reasons": list(p.reasons), "cost": round(p.cost, 1), "benefit": round(p.benefit, 1)}
        self.transfers.append(tr)
        self.vehicle["busy"] = True
        self.log("TRANSFER", id=tid, state="SUGGESTED", sku=p.sku, frm=p.frm, to=p.to, qty=p.qty, reasons=list(p.reasons))
        try:
            yield self.env.timeout(costs.approval_s)  # benchmark rule: the manager approves after re-checking
            pos = self._transfer_positions()
            spare_now = TR.spare(pos[(p.frm, p.sku)]) if (p.frm, p.sku) in pos else 0
            need_now = TR.need(pos[(p.to, p.sku)]) if (p.to, p.sku) in pos else 0
            q = TR.quantity(need_now, spare_now, p.qty, int(self.r2["transfers"]["pack_size"]))
            if q <= 0 or not self.rain.new_trips_allowed:
                tr["state"] = "CANCELLED"
                self.log("TRANSFER", id=tid, state="CANCELLED", why="recheck at approval")
                return
            tr["qty"], tr["state"] = q, "APPROVED"
            self.log("TRANSFER", id=tid, state="APPROVED", qty=q)
            if self.stock.try_reserve(p.frm, tid, {p.sku: q}):
                tr["state"] = "CANCELLED"
                self.log("TRANSFER", id=tid, state="CANCELLED", why="stock changed (version check)")
                return
            tr["state"] = "RESERVED"
            self.log("STOCK_RESERVE", order=tid, key=tid, store=p.frm, lines={p.sku: q}, transfer=True)
            if self.vehicle["at"] != p.frm:
                yield from self._vehicle_leg(self.vehicle["at"], p.frm, tid)
            yield self.env.timeout(costs.packing_s)
            while not self.rain.new_trips_allowed or not self._leg_ok(self.profile(), p.frm, p.to):
                yield self.env.timeout(60)  # no transfer trips in severe rain or over a closed road
            lines = self.stock.dispatch_transfer(tid)
            tr["state"] = "IN_TRANSIT"
            self.log("TRANSFER_DISPATCH", id=tid, store=p.frm, lines=lines)
            yield from self._vehicle_leg(p.frm, p.to, tid)
            yield self.env.timeout(costs.shelving_s)
            self.stock.receive_transfer(p.to, p.sku, q)
            tr["state"], tr["received_t"] = "RECEIVED", self.env.now
            self.log("TRANSFER_RECEIVE", id=tid, store=p.to, sku=p.sku, qty=q)
        finally:
            self.vehicle["busy"] = False

    def _vehicle_leg(self, a, b, tid):
        while not self.rain.new_trips_allowed or not self._leg_ok(self.profile(), a, b):
            yield self.env.timeout(60)  # same rules as riders: no trip in severe rain or over an unproved closed road
        dep = self.env.now
        prof, base, planned, var, total = self._leg_values(a, b, dep, self.cond)
        self.log("LEG_START", rider="VEHICLE", order=tid, kind="transfer", frm=a, to=b, profile=prof, condition=self.cond,
                 base_s=base[0], planned_s=planned, variation=var, actual_s=total, dist_m=base[1],
                 closure_matrix=self.guard.matrix_version())
        yield self.env.timeout(total)
        self.vehicle["km"] += base[1] / 1000
        self.vehicle["at"] = b
        self.log("LEG_END", rider="VEHICLE", order=tid, kind="transfer", took_s=total, dist_m=base[1], profile=prof)
