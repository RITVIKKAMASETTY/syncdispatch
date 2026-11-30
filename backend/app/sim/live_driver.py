"""Live replay driver (Step 3): the simulated customers, stores and riders of ONE scenario tape.

Every action goes through the SAME HTTP API a person uses (demo login, Idempotency-Key derived from the run id
and the tape event, X-Run-Id so a late command from an earlier run is rejected). The driver only OBSERVES the
system by reading PostgreSQL (read-only) - offers, packed orders, rider state - and never writes to it.

Shared code, not copies: ride times come from app.sim.engine.leg_values (same hidden variation as the benchmark),
road values from the same matrices (RoadLookup), breaks and shift ends from domain.flow.break_due /
should_end_shift on the rider's own WorkLedger, picker counts from the tape. Rider positions are SIMULATED along
planned road shapes (not GPS) and published, throttled, to the rider.telemetry stream and a Redis hash.

Restart-safe: the order -> tape mapping and progress live in Redis; on start the driver re-reads riders, offers
and picking from the database and re-sends unconfirmed order attempts with the SAME idempotency keys.
"""
from __future__ import annotations

import heapq
import http.client
import os
import queue
import threading
import time
import urllib.parse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import orjson
import redis
from sqlalchemy import select

from app.adapters.db.models import Assignment, AuditLog, DevControl, Order, PickingTask, Rider, TravelCondition
from app.adapters.db.session import get_sessionmaker
from app.domain import events as E
from app.domain.flow import BreakPolicy, break_due, should_end_shift
from app.logging import configure_logging, get_logger
from app.ports import GeoPoint
from app.services.common import ledger_of
from app.services.context import build_context
from app.sim.engine import SEVERITY, RoadLookup, leg_values
from app.sim.live_seed import make_tape
from app.sim.world import map_inputs
from app.workers.base import Heartbeat

log = get_logger("sim-driver")
ACTIVE = ("OFFERED", "ACCEPTED", "AT_STORE", "COLLECTED")


class ApiDown(Exception):
    pass


# ---------------------------------------------------------------- HTTP client (thread-local keep-alive)

class Api:
    def __init__(self, base_url: str, run_id: str):
        u = urllib.parse.urlparse(base_url)
        self.host, self.port, self.run_id = u.hostname, u.port, run_id
        self.local = threading.local()
        self.tokens: dict[tuple[str, str], tuple[str, float]] = {}
        self.lock = threading.Lock()

    def _raw(self, method: str, path: str, body=None, headers: dict | None = None):
        for attempt in range(5):
            c = getattr(self.local, "c", None)
            if c is None:
                c = self.local.c = http.client.HTTPConnection(self.host, self.port, timeout=30)
            try:
                c.request(method, "/api/v1" + path, body=orjson.dumps(body) if body is not None else None,
                          headers={"Content-Type": "application/json", **(headers or {})})
                r = c.getresponse()
                data = r.read()
                try:
                    out = orjson.loads(data) if data else None
                except orjson.JSONDecodeError:
                    out = None
                if r.status in (502, 503, 504) and attempt < 4:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                return r.status, out
            except (http.client.HTTPException, OSError):
                self.local.c = None
                time.sleep(0.2 * (attempt + 1))
        raise ApiDown(path)

    def token(self, role: str, subject: str) -> str:
        with self.lock:
            t = self.tokens.get((role, subject))
        if t and t[1] - time.time() > 60:
            return t[0]
        st, body = self._raw("POST", "/auth/demo-login", {"role": role, "subject_id": subject})
        if st != 200:
            raise ApiDown(f"login {role}:{subject} -> {st} {body}")
        exp = datetime.fromisoformat(body["expires_at"]).timestamp()
        with self.lock:
            self.tokens[(role, subject)] = (body["token"], exp)
        return body["token"]

    def cmd(self, role: str, subject: str, path: str, key: str, body: dict | None = None):
        for _ in range(2):
            h = {"Authorization": f"Bearer {self.token(role, subject)}", "Idempotency-Key": key[:128],
                 "X-Run-Id": self.run_id}
            st, data = self._raw("POST", path, body if body is not None else {}, h)
            if st != 401:
                return st, data
            with self.lock:
                self.tokens.pop((role, subject), None)
        return st, data


# ---------------------------------------------------------------- actor state (main thread only)

@dataclass
class Leg:
    kind: str
    a: str
    b: str
    order: str | None
    depart_t: float
    total: float
    done: float = 0.0  # fraction completed at seg_t
    seg_t: float = 0.0
    version: int = 0
    profile: str = "dry"
    on_end: object = None

    def progress(self, t: float) -> float:
        if self.total <= 0:
            return 1.0
        return max(0.0, min(1.0, self.done + (t - self.seg_t) / self.total))

    def end_t(self) -> float:
        return self.seg_t + (1.0 - self.done) * self.total


@dataclass
class RiderActor:
    id: str
    shift_start: float
    shift_end: float
    start_store: str
    absent: bool
    point: str
    status: str = "OFF_DUTY"
    inflight: bool = False
    ended: bool = False
    leg: Leg | None = None
    leg_version: int = 0
    assignment: str | None = None
    order: str | None = None
    drops: list = field(default_factory=list)  # Step 4: [(assignment id, order uuid)] still to deliver, in order


@dataclass
class StoreActor:
    id: str
    queue: deque = field(default_factory=deque)
    busy: int = 0
    picking: set = field(default_factory=set)


@dataclass
class LiveOrder:
    tape_id: str
    uuid: str
    store: str
    point: str
    items: list  # [(item id, sku)]
    pick_s: float
    handover_factor: float


class Driver:
    def __init__(self):
        configure_logging("sim-driver")
        self.sf = get_sessionmaker()
        self.ctx = build_context("sim-driver", self.sf)  # run clock, routing (for road shapes), limits, rules
        self.clock = self.ctx.clock
        st = self.clock.state
        self.run_id = st.run_id
        info = st.info or {}
        self.tape, self.cfg, _ = make_tape(st.scenario, st.seed, info.get("roster_size"))
        if self.tape.sha256 != info.get("tape_sha256"):
            raise SystemExit("tape checksum differs from the one this run was seeded with; refusing to drive it")
        self.midnight = self.tape.day_midnight_utc()
        self.reg, matrix = map_inputs()
        self.stores_list = sorted(self.tape.initial_stock)
        self.roads = RoadLookup(matrix, self.stores_list)
        self.rules, self.limits, self.policy = self.ctx.rules, self.ctx.limits, BreakPolicy()
        self.redis = redis.Redis.from_url(self.ctx.settings.redis_url)
        self.api = Api(os.environ.get("SIM_API_URL", "http://127.0.0.1:8011"), self.run_id)
        self.pool = ThreadPoolExecutor(max_workers=int(os.environ.get("SIM_DRIVER_THREADS", "12")))
        self.done: queue.SimpleQueue = queue.SimpleQueue()
        self.timers: list = []
        self._seq = 0
        self.orders: dict[str, LiveOrder] = {}
        self.by_uuid: dict[str, LiveOrder] = {}
        self.outcome: dict[str, str] = {}
        self.riders = {r.id: RiderActor(r.id, r.shift_start, r.shift_end, r.start_store, r.absent, r.start_store)
                       for r in self.tape.riders}
        self.stores = {s: StoreActor(s) for s in self.stores_list}
        self.manual: dict[str, set] = {"rider": set(), "store": set()}
        self.cond, self.cond_version = "DRY", None
        self.shapes: dict[tuple, list] = {}
        self.shape_pending: set = set()
        self.stats = {"attempts_sent": 0, "confirmed": 0, "refused_stock": 0, "refused_capacity": 0, "errors": 0,
                      "actions": 0, "stale_rejected": 0, "absent": 0, "replans": 0}
        self.finished = False
        self.judge_errors: dict = {}
        self.stop = threading.Event()
        self.orders_key = f"sim:orders:{self.run_id}"
        self.pos_key = f"sim:pos:{self.run_id}"
        self.drv_key = f"sim:driver:{self.run_id}"

    # ------------------------------------------------------------ time and scheduling
    def t(self) -> float:
        return (self.clock.now() - self.midnight).total_seconds()

    def dt(self, t: float) -> datetime:
        return self.midnight + timedelta(seconds=t)

    def sec(self, d: datetime) -> float:
        return (d - self.midnight).total_seconds()

    def at(self, t: float, fn, *args) -> None:
        self._seq += 1
        heapq.heappush(self.timers, (t, self._seq, fn, args))

    def submit(self, fn, then, *ctx) -> None:
        self.stats["actions"] += 1
        fut = self.pool.submit(fn)
        fut.add_done_callback(lambda f: self.done.put((then, ctx, f)))

    def drain(self) -> None:
        while True:
            try:
                then, ctx, f = self.done.get_nowait()
            except queue.Empty:
                return
            try:
                res = f.result()
            except Exception as exc:  # API unreachable: count it; the actor is re-synchronised from the database
                self.stats["errors"] += 1
                log.warning("action_failed", error=f"{type(exc).__name__}: {exc}")
                res = (0, None)
            if res and res[0] == 409 and isinstance(res[1], dict) and \
                    (res[1].get("error") or {}).get("code") in ("STALE_RUN", "RUN_RESETTING"):
                self.stats["stale_rejected"] += 1
                self.stop.set()  # this run is over; the launcher starts a new driver
                return
            try:
                then(res, *ctx)
            except Exception as exc:
                self.stats["errors"] += 1
                log.error("callback_failed", error=f"{type(exc).__name__}: {exc}")

    def ok(self, res) -> bool:
        return bool(res) and 200 <= res[0] < 300

    def is_manual(self, kind: str, ident: str | None) -> bool:
        return ident in self.manual[kind]

    # ------------------------------------------------------------ the tape's outside events
    def schedule_tape(self, t0: float) -> None:
        """Future tape events. Past order attempts and shift starts are handled by restore(); past restocks and
        weather changes are re-sent with their original keys (an already applied one is only replayed)."""
        tp = self.tape
        for o in tp.orders:
            if o.t >= t0:
                self.at(o.t, self.place_order, o)
        for r in tp.riders:
            if r.shift_start >= t0:
                self.at(r.shift_start, self.shift_start, r.id)
            self.at(max(t0, r.shift_end), self.safe_point, r.id)
        for rs in tp.restocks:
            self.at(rs.t, self.restock, rs)
        if (tp.notes or {}).get("ruleset") == "v2":
            self._schedule_v2(tp, t0)
        else:
            for t, c in tp.weather:
                if t > 0:
                    self.at(t, self.weather, t, c)
        self.at(max(t0, tp.open_s), self.sweep)
        self.at(tp.hard_stop_s, self.finish)

    def place_order(self, o) -> None:
        if o.id in self.outcome:
            return  # already answered (restart)
        body = {"location_id": o.point_id, "missing_item_mode": o.mode, "missing_item_backup": o.backup,
                "items": [{"sku": sku, "qty": q, "substitute_sku": o.substitutes.get(sku)} for sku, q in o.basket]}
        self.stats["attempts_sent"] += 1
        key = f"{self.run_id}:{o.id}"
        self.submit(lambda: self.api.cmd("customer", o.point_id, "/customer/orders", key, body), self._placed, o)

    def _placed(self, res, o) -> None:
        st, body = res
        if o.id in self.outcome:
            return  # the same attempt answered twice (restart re-send with the same key)
        if st == 201:
            lo = LiveOrder(o.id, body["id"], body["store_id"], o.point_id, [(i["id"], i["sku"]) for i in body["items"]],
                           o.pick_s, o.handover_factor)
            self._remember(lo, "CONFIRMED")
            self.stats["confirmed"] += 1
            self.store_order(lo)
            return
        code = (body or {}).get("error", {}).get("code") if isinstance(body, dict) else None
        if code in ("LATER_SLOT_OFFERED", "INTAKE_PAUSED"):  # Step 6: an unconfirmed later slot / paused intake
            code = "REFUSED_CAPACITY"
        if code in ("NO_SINGLE_STORE", "REFUSED_CAPACITY"):
            self.outcome[o.id] = code
            self.stats["refused_stock" if code == "NO_SINGLE_STORE" else "refused_capacity"] += 1
            self.redis.hset(self.orders_key, o.id, orjson.dumps({"outcome": code}))
            return
        self.stats["errors"] += 1
        log.warning("order_attempt_failed", order=o.id, status=st, code=code)
        if st in (0, 503) and not self.finished:  # unavailable: the customer tries again a minute later, same key
            self.at(self.t() + 60, self.place_order, o)

    def _remember(self, lo: LiveOrder, outcome: str) -> None:
        self.orders[lo.tape_id], self.by_uuid[lo.uuid] = lo, lo
        self.outcome[lo.tape_id] = outcome
        self.redis.hset(self.orders_key, lo.tape_id, orjson.dumps(
            {"uuid": lo.uuid, "store": lo.store, "items": lo.items, "outcome": outcome}))

    def restock(self, rs) -> None:
        body = {"restock_id": rs.id, "store_id": rs.store_id, "sku": rs.sku, "qty": rs.qty}
        self.submit(lambda: self.api.cmd("ops", "ops", "/ops/sim/restock", f"{self.run_id}:{rs.id}", body),
                    lambda res: None if self.ok(res) else log.warning("restock_failed", id=rs.id, res=res[0]))

    def weather(self, t, c) -> None:
        if self.ctx.settings.ruleset == "v2":  # Step 6: a weather READING; Rain Mode decides the level
            from app.services.step6_common import rules as _r6
            mm = _r6()["rain"]["mm_for_v1_condition"].get(c, 0.0)
            self.submit(lambda: self.api.cmd("ops", "ops", "/ops/weather", f"{self.run_id}:W:{int(t)}", {"mm": mm}),
                        lambda res: None if self.ok(res) else log.warning("weather_failed", condition=c, res=res[0]))
            return
        self.submit(lambda: self.api.cmd("ops", "ops", "/ops/dev/travel-condition", f"{self.run_id}:W:{int(t)}",
                                         {"condition": c}),
                    lambda res: None if self.ok(res) else log.warning("weather_failed", condition=c, res=res[0]))

    def finish(self) -> None:
        """Hard stop of the simulated day: freeze the shared clock (open work stays visible as unfinished)."""
        self.finished = True
        self.submit(lambda: self.api.cmd("ops", "ops", "/ops/sim/control", f"{self.run_id}:finish",
                                         {"action": "pause", "run_id": self.run_id}), lambda res: None)

    # ------------------------------------------------------------ stores (picker pools from the tape)
    def pickers(self, t: float) -> int:
        n = self.tape.pickers["default"]
        for a, b, k in self.tape.pickers["windows"]:
            if a <= t < b:
                n = k
        return n

    def store_order(self, lo: LiveOrder) -> None:
        s = self.stores.get(lo.store)
        if s is None or self.is_manual("store", lo.store):
            return
        s.queue.append(lo.uuid)
        self.try_pick(s)

    def try_pick(self, s: StoreActor) -> None:
        if self.is_manual("store", s.id):
            return
        while s.busy < self.pickers(self.t()) and s.queue:
            uid = s.queue.popleft()
            lo = self.by_uuid.get(uid)
            if lo is None:
                continue
            s.busy += 1
            s.picking.add(uid)
            key = f"{self.run_id}:{lo.tape_id}:start"
            self.submit(lambda lo=lo, key=key: self.api.cmd("store", s.id, f"/store/orders/{lo.uuid}/start-picking", key),
                        self._pick_started, s, lo)

    def _pick_started(self, res, s: StoreActor, lo: LiveOrder) -> None:
        if not self.ok(res):  # cancelled meanwhile, or already picking (restart): re-read on the next sweep
            s.busy -= 1
            s.picking.discard(lo.uuid)
            self.try_pick(s)
            return
        started = res[1].get("picking_started_at") if isinstance(res[1], dict) else None
        t0 = self.sec(datetime.fromisoformat(started)) if started else self.t()
        self.at(t0 + lo.pick_s, self.finish_pick, s.id, lo.uuid)  # HIDDEN picking time revealed now

    def finish_pick(self, store_id: str, uid: str) -> None:
        s, lo = self.stores[store_id], self.by_uuid[uid]
        if self.is_manual("store", store_id):  # a person took over this store: they finish the picking
            s.busy = max(0, s.busy - 1)
            s.picking.discard(uid)
            return

        def job():
            missing = self._judge_missing(store_id, lo)
            for sku, q in missing.items():  # Step 6 judge stock error: the picker's shelf check finds it
                st, body = self.api.cmd("store", store_id, f"/store/orders/{uid}/missing",
                                        f"{self.run_id}:{lo.tape_id}:missing:{sku}", {"sku": sku, "qty": q})
                if st >= 400 or (isinstance(body, dict) and body.get("action") not in ("SUBSTITUTE", "SEND_REST", "SPLIT")):
                    return st, None  # moved / asked / cancelled: the store's queue is re-read on the next sweep
            for item_id, _sku in lo.items:
                if _sku in missing:
                    continue
                st, _ = self.api.cmd("store", store_id, f"/store/orders/{uid}/items/{item_id}/pick",
                                     f"{self.run_id}:{lo.tape_id}:pick:{item_id}", {"picked": True})
                if st >= 400:
                    return st, None
            return self.api.cmd("store", store_id, f"/store/orders/{uid}/pack", f"{self.run_id}:{lo.tape_id}:pack")
        self.submit(job, self._packed, s, lo)

    def _packed(self, res, s: StoreActor, lo: LiveOrder) -> None:
        s.busy = max(0, s.busy - 1)
        s.picking.discard(lo.uuid)
        self.try_pick(s)

    # ------------------------------------------------------------ riders
    def shift_start(self, rid: str) -> None:
        r = self.riders[rid]
        if r.absent:
            self.stats["absent"] += 1
            return  # does not show up (revealed only now, at the shift start)
        if self.is_manual("rider", rid) or r.status != "OFF_DUTY" or r.ended or r.inflight:
            return
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", rid, "/rider/duty/on", f"{self.run_id}:{rid}:duty_on"),
                    self._rider_synced, r)

    def safe_point(self, rid: str, led=None, row=None) -> None:
        """Rider idle at a store: end the shift, take the break (shared policy), or stay available for offers."""
        r = self.riders[rid]
        if r.inflight or r.ended or self.is_manual("rider", rid):
            return
        if row is None:
            with self.sf() as s:
                row = s.get(Rider, rid)
        if row is None or row.status != "IDLE":
            return
        now = self.clock.now()
        led = led or ledger_of(row)
        end = row.shift_end_at or self.dt(r.shift_end)
        if should_end_shift(self.limits, led, now, end):
            r.inflight = True
            self.submit(lambda: self.api.cmd("rider", rid, "/rider/duty/off", f"{self.run_id}:{rid}:duty_off"),
                        self._rider_synced, r)
        elif break_due(self.policy, self.limits, led, now, row.planned_break_after_s or 1e12, end):
            r.inflight = True
            key = f"{self.run_id}:{rid}:break:{int(self.t())}"
            self.submit(lambda: self.api.cmd("rider", rid, "/rider/break/start", key), self._rider_synced, r)

    def _rider_synced(self, res, r: RiderActor) -> None:
        r.inflight = False
        if self.ok(res) and isinstance(res[1], dict):
            me = res[1].get("me", res[1])
            r.status = me["rider"]["status"]
            if r.status == "OFF_DUTY" and self.t() >= r.shift_start:
                r.ended = (me.get("work") or {}).get("shift_s", 0) > 0 or self.t() >= r.shift_end
        else:
            self.reconcile_rider(r.id)

    def accept(self, r: RiderActor, aid: str, order_uuid: str) -> None:
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", r.id, f"/rider/assignments/{aid}/accept", f"{self.run_id}:{aid}:accept"),
                    self._accepted, r, aid, order_uuid)

    def _accepted(self, res, r: RiderActor, aid: str, order_uuid: str) -> None:
        r.inflight = False
        if not (self.ok(res) and res[1].get("accepted")):
            self.reconcile_rider(r.id)  # blocked by the Safety Guard on acceptance, expired or cancelled
            return
        me = res[1].get("me") or {}
        tasks = [t for t in [me.get("active")] + list(me.get("active_batch") or []) if t]
        tasks.sort(key=lambda t: t.get("drop_index", 1))
        r.drops = [(t["assignment_id"], t["order_id"]) for t in tasks] or [(aid, order_uuid)]
        aid, order_uuid = r.drops[0]
        lo = self.by_uuid.get(order_uuid)
        if lo is None:
            return self.reconcile_rider(r.id)
        r.status, r.assignment, r.order = "BUSY", aid, order_uuid
        self.start_leg(r, "to_store", r.point, lo.store, lo.uuid, self.t(), self.arrive)

    def arrive(self, r: RiderActor) -> None:
        lo = self.by_uuid[r.order]
        aid = r.assignment
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", r.id, f"/rider/assignments/{aid}/arrive", f"{self.run_id}:{aid}:arrive"),
                    self._arrived, r, lo)

    def _arrived(self, res, r: RiderActor, lo: LiveOrder) -> None:
        r.inflight = False
        if not self.ok(res):
            return self.reconcile_rider(r.id)
        r.point = lo.store  # waits at the store; the observer collects as soon as the order is packed

    def collect(self, r: RiderActor, aid: str) -> None:
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", r.id, f"/rider/assignments/{aid}/collect", f"{self.run_id}:{aid}:collect"),
                    self._collected, r, aid)

    def _collected(self, res, r: RiderActor, aid: str) -> None:
        r.inflight = False
        if not self.ok(res):
            return self.reconcile_rider(r.id)
        lo = self.by_uuid[r.order]  # one collection covers every bag of the trip
        self.start_leg(r, "to_customer", lo.store, lo.point, lo.uuid, self.t(), self.handover)

    def handover(self, r: RiderActor) -> None:
        lo = self.by_uuid[r.order]
        r.point = lo.point
        wait = self.rules.handover_s(self.cond) * lo.handover_factor  # HIDDEN handover time revealed now
        self.at(self.t() + wait, self.deliver, r.id, r.assignment)

    def deliver(self, rid: str, aid: str) -> None:
        r = self.riders[rid]
        if self.is_manual("rider", rid) or r.assignment != aid:
            return
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", rid, f"/rider/assignments/{aid}/deliver", f"{self.run_id}:{aid}:deliver"),
                    self._delivered, r, aid)

    def _delivered(self, res, r: RiderActor, aid: str) -> None:
        r.inflight = False
        if not self.ok(res):
            return self.reconcile_rider(r.id)
        me = res[1]
        lo = self.by_uuid[r.order]
        r.status = me["rider"]["status"]
        r.drops = [d for d in r.drops if d[0] != aid]
        if r.drops:  # Step 4 batch: ride on to the next drop (same trip, no return yet)
            r.assignment, r.order = r.drops[0]
            nxt = self.by_uuid.get(r.order)
            if nxt is None:
                return self.reconcile_rider(r.id)
            self.start_leg(r, "to_customer", lo.point, nxt.point, nxt.uuid, self.t(), self.handover)
            return
        r.assignment = None
        if r.status == "RETURNING":
            dest = me["rider"].get("return_store_id") or lo.store
            self.start_leg(r, "return", lo.point, dest, lo.uuid, self.t(), lambda rr, aid=aid: self.returned(rr, aid))
        else:
            r.order = None

    def returned(self, r: RiderActor, aid: str) -> None:
        dest = r.leg.b if r.leg else r.point
        r.inflight = True
        self.submit(lambda: self.api.cmd("rider", r.id, "/rider/return/arrived", f"{self.run_id}:{aid}:returned"),
                    self._back, r, dest)

    def _back(self, res, r: RiderActor, dest: str) -> None:
        r.inflight = False
        r.leg, r.order = None, None
        if not self.ok(res):
            return self.reconcile_rider(r.id)
        r.point, r.status = dest, "IDLE"
        self.safe_point(r.id)

    # ------------------------------------------------------------ movement (shared ride rule)
    def start_leg(self, r: RiderActor, kind: str, a: str, b: str, order: str | None, depart_t: float, on_end) -> None:
        r.leg_version += 1
        if a == b:
            r.leg = None
            self.at(self.t(), self._leg_end, r.id, r.leg_version, on_end)
            return
        try:
            prof, base, planned, var, total = leg_values(self.rules, self.cfg["travel"], self.tape.travel_seed,
                                                         self.roads.leg, a, b, depart_t, self.cond, self.dt(depart_t))
        except (TypeError, KeyError) as exc:  # no matrix value for this pair: ride on at a cautious 15 km/h
            pa, pb = self.reg.get(a), self.reg.get(b)
            km = 0.0 if not (pa and pb) else (((pa.lat - pb.lat) * 111.0) ** 2 + ((pa.lng - pb.lng) * 108.5) ** 2) ** 0.5
            prof, total = self.rules.rule(self.cond).base_profile, max(60.0, km * 1.4 / 15 * 3600)
            log.warning("leg_without_matrix_value", a=a, b=b, error=str(exc))
        r.leg = Leg(kind, a, b, order, depart_t, total, 0.0, depart_t, r.leg_version, prof, on_end)
        self._want_shape(prof, a, b)
        self.at(r.leg.end_t(), self._leg_end, r.id, r.leg_version, on_end)

    def _leg_end(self, rid: str, version: int, on_end) -> None:
        r = self.riders[rid]
        if version != r.leg_version or self.is_manual("rider", rid):
            return  # re-planned (new end time scheduled) or handed to a person
        if r.leg is not None:
            r.point = r.leg.b
        if r.leg is not None and r.leg.kind != "return":
            r.leg = None
        on_end(r)

    def replan_legs(self, new_cond: str) -> None:
        """A stricter condition re-plans the REMAINING time of legs in progress; never faster (as the benchmark)."""
        t = self.t()
        for r in self.riders.values():
            lg = r.leg
            if lg is None or lg.version != r.leg_version or self.is_manual("rider", r.id):
                continue
            try:
                *_, ntotal = leg_values(self.rules, self.cfg["travel"], self.tape.travel_seed, self.roads.leg, lg.a,
                                        lg.b, lg.depart_t, new_cond, self.dt(lg.depart_t))
            except (TypeError, KeyError):
                continue
            done = lg.progress(t)
            if (1 - done) * ntotal > (1 - done) * lg.total:
                lg.done, lg.seg_t, lg.total = done, t, ntotal
                r.leg_version += 1
                lg.version = r.leg_version
                self.at(lg.end_t(), self._leg_end, r.id, r.leg_version, lg.on_end)
                self.stats["replans"] += 1

    # ------------------------------------------------------------ observing the system (read-only database)
    def poll(self) -> None:
        with self.sf() as s:
            rows = s.execute(select(Assignment.id, Assignment.rider_id, Assignment.order_id, Assignment.status,
                                    Order.status).join(Order, Order.id == Assignment.order_id)
                             .where(Assignment.status.in_(("OFFERED", "AT_STORE")), Assignment.run_id == self.run_id)).all()
            tc = s.get(TravelCondition, 1)
        at_store: dict[str, list] = {}
        for aid, rid, oid, ast, ost in rows:
            if ast == "AT_STORE":
                at_store.setdefault(rid, []).append((str(aid), str(oid), ost))
        for aid, rid, oid, ast, ost in rows:
            r = self.riders.get(rid)
            if r is None or r.inflight or self.is_manual("rider", rid):
                continue
            if ast == "OFFERED":
                self.accept(r, str(aid), str(oid))  # simulated riders accept eligible offers at once
            elif ast == "AT_STORE" and all(x[2] == "PACKED" for x in at_store.get(rid, [])):
                here = {x[0] for x in at_store[rid]}  # drops still on this trip (a split may have removed one)
                r.drops = [d for d in r.drops if d[0] in here] or [(x[0], x[1]) for x in at_store[rid]]
                r.assignment, r.order = r.drops[0]
                self.collect(r, r.assignment)
        self._judge_poll()
        if tc is not None and tc.version != self.cond_version:
            worse = self.cond_version is not None and SEVERITY[tc.condition] > SEVERITY[self.cond]
            self.cond, self.cond_version = tc.condition, tc.version
            if worse:
                self.replan_legs(tc.condition)

    # ------------------------------------------------------------ Step 6/7: v2 tape events in a live replay
    def _schedule_v2(self, tp, t0: float) -> None:
        """Outside events of a v2 tape, sent through the same API a person would use."""
        from app.sim.tape_v2 import disruption
        w = disruption(tp, "weather_mm") or {"readings": [[0, 0.0]]}
        steps = sorted(w["readings"])
        every = int(w.get("every_s", 60))

        def mm_at(t):
            v = 0.0
            for a, x in steps:
                if a <= t:
                    v = x
            return v
        # a weather station reports every minute (the rain rules treat data older than 5 minutes as stale)
        start = int(t0 // every) * every
        for t in range(start, int(tp.hard_stop_s) + 1, every):
            self.at(max(t, t0), self._mm, t, mm_at(t))
        for t, p in (disruption(tp, "rain_forecast") or {}).get("items", []):
            if t >= t0:
                self.at(t, self._mm, t, None, p)
        for t, rid in (disruption(tp, "rider_stop") or {}).get("items", []):
            if t >= t0:
                self.at(t, lambda rid=rid, t=t: self.submit(
                    lambda: self.api.cmd("rider", rid, "/rider/stop", f"{self.run_id}:stop:{rid}"), lambda res: None))
        for st, sku, units in (disruption(tp, "stock_error") or {}).get("items", []):
            self.judge_errors[(st, sku)] = self.judge_errors.get((st, sku), 0) + int(units)  # hidden: found at picking
        for d in tp.disruptions:
            if d.get("type") == "closure" and d["report"]["t"] >= t0:
                sid = d["section"]
                self.at(d["report"]["t"], lambda sid=sid: self.submit(lambda: self.api.cmd(
                    "rider", self.tape.riders[0].id, "/rider/road-report", f"{self.run_id}:road:{sid}",
                    {"section_id": sid}), lambda res: None))
                self.at(d["clear_t"], lambda sid=sid: self.submit(lambda: self.api.cmd(
                    "ops", "ops", f"/ops/closures/{sid}/clear-seen", f"{self.run_id}:clear:{sid}"), lambda res: None))

    def _mm(self, t, mm, prob=None) -> None:
        body = {"mm": mm} if prob is None else {"prob_heavy_30": prob}
        self.submit(lambda: self.api.cmd("ops", "ops", "/ops/weather", f"{self.run_id}:mm:{int(t)}:{prob is not None}", body),
                    lambda res: None if self.ok(res) else log.warning("weather_reading_failed", res=res[0]))

    # ------------------------------------------------------------ Step 6 judge test buttons (live runs only)
    def _judge_poll(self) -> None:
        from app.adapters.db.models import JudgeAction
        with self.sf() as s, s.begin():
            rows = s.execute(select(JudgeAction).where(JudgeAction.applied.is_(False), JudgeAction.run_id == self.run_id)
                             .order_by(JudgeAction.id).with_for_update(skip_locked=True)).scalars().all()
            for j in rows:
                p = j.params or {}
                if j.kind == "stock_error":
                    k = (p.get("store_id", "S1"), p.get("sku"))
                    self.judge_errors[k] = self.judge_errors.get(k, 0) + int(p.get("units", 3))
                elif j.kind == "demand_surge":
                    self._judge_surge(float(p.get("factor", 1.8)), float(p.get("minutes", 20)), j.id)
                j.applied = True

    def _judge_missing(self, store_id: str, lo) -> dict:
        """Shelf units the judge removed (hidden from planners): the first orders picking that SKU find one missing
        unit each until the error is used up. A button without a SKU hits the first item of the next order."""
        out = {}
        skus = [sku for _i, sku in lo.items]
        for (st, sku), units in list(self.judge_errors.items()):
            if st != store_id or units <= 0:
                continue
            hit = sku if sku in skus else (skus[0] if sku is None and skus else None)
            if hit is not None and hit not in out:
                out[hit] = 1
                self.judge_errors[(st, sku)] = units - 1
        return out

    def _judge_surge(self, factor: float, minutes: float, jid: int) -> None:
        """Extra customers: copies of upcoming tape baskets at other delivery points (deterministic per button)."""
        from app.sim.rng import stream
        t0 = self.t()
        later = [o for o in self.tape.orders if t0 <= o.t < t0 + minutes * 60]
        r = stream(self.tape.seed, "judge-surge", jid)
        extra = int(len(later) * max(0.0, factor - 1.0))
        for k in range(extra):
            base = later[int(r.random() * len(later))] if later else None
            if base is None:
                break
            from dataclasses import replace as _rep
            o = _rep(base, id=f"J{jid}-{k:04d}", t=t0 + r.random() * minutes * 60)
            self.at(o.t, self.place_order, o)

    def refresh_manual(self) -> None:
        with self.sf() as s:
            rows = s.execute(select(DevControl.key, DevControl.value).where(DevControl.key.like("sim.manual.%"))).all()
        new = {"rider": set(), "store": set()}
        for k, v in rows:
            _, _, kind, ident = k.split(".", 3)
            if v == "1":
                new.setdefault(kind, set()).add(ident)
        for rid in self.manual["rider"] - new["rider"]:  # handed back to the simulator: re-read its state
            self.at(self.t(), self.reconcile_rider, rid)
        for sid in self.manual["store"] - new["store"]:
            self.at(self.t(), self.reconcile_store, sid)
        self.manual = new

    def sweep(self) -> None:
        """Every simulated minute: idle riders at a safe point (break / shift end) and picker-window changes."""
        if self.finished:
            return
        with self.sf() as s:
            idle = s.execute(select(Rider).where(Rider.status == "IDLE")).scalars().all()
            for row in idle:
                r = self.riders.get(row.id)
                if r is not None and not r.inflight and r.leg is None and not self.is_manual("rider", row.id):
                    r.status = "IDLE"  # e.g. a break ended by the scheduler
                    self.safe_point(row.id, row=row)
        for st in self.stores.values():
            self.try_pick(st)
        self.at(self.t() + 60, self.sweep)

    # ------------------------------------------------------------ re-synchronising from the database
    def reconcile_rider(self, rid: str) -> None:
        r = self.riders.get(rid)
        if r is None or self.is_manual("rider", rid):
            return
        t = self.t()
        with self.sf() as s:
            row = s.get(Rider, rid)
            a, o = (s.execute(select(Assignment, Order).join(Order, Order.id == Assignment.order_id)
                              .where(Assignment.rider_id == rid, Assignment.status.in_(ACTIVE))).first() or (None, None))
            last = s.execute(select(Assignment).where(Assignment.rider_id == rid, Assignment.status == "COMPLETED")
                             .order_by(Assignment.completed_at.desc()).limit(1)).scalars().first()
        if row is None:
            return
        r.leg_version += 1
        r.leg, r.inflight, r.status = None, False, row.status
        r.point = row.point_id or r.point
        r.assignment = str(a.id) if a is not None else None
        r.order = str(o.id) if o is not None else None
        lo = self.by_uuid.get(r.order) if r.order else None
        if row.status == "OFF_DUTY":
            r.ended = (row.shift_seconds or 0) > 0 or t >= r.shift_end
            if not r.ended and r.shift_start <= t:
                self.at(t, self.shift_start, rid)
        elif row.status == "IDLE":
            self.at(t, self.safe_point, rid)
        elif row.status == "BUSY" and a is not None and lo is not None:
            if a.status == "ACCEPTED" and a.accepted_at is not None:
                self.start_leg(r, "to_store", a.rider_point_id or r.point, lo.store, lo.uuid, self.sec(a.accepted_at),
                               self.arrive)
            elif a.status == "COLLECTED" and a.collected_at is not None:
                self.start_leg(r, "to_customer", lo.store, lo.point, lo.uuid, self.sec(a.collected_at), self.handover)
            # OFFERED / AT_STORE: the observer accepts / collects
        elif row.status == "RETURNING" and last is not None:
            lo2 = self.by_uuid.get(str(last.order_id))
            frm = (lo2.point if lo2 else None) or row.point_id
            dest = row.return_store_id or (lo2.store if lo2 else r.start_store)
            r.order = str(last.order_id)
            self.start_leg(r, "return", frm, dest, r.order, self.sec(last.completed_at or self.clock.now()),
                           lambda rr, aid=str(last.id): self.returned(rr, aid))

    def reconcile_store(self, sid: str) -> None:
        st = self.stores.get(sid)
        if st is None or self.is_manual("store", sid):
            return
        with self.sf() as s:
            rows = s.execute(select(Order).where(Order.store_id == sid, Order.run_id == self.run_id,
                                                 Order.status.in_(("CONFIRMED", "PICKING")))
                             .order_by(Order.created_at, Order.id)).scalars().all()
        st.queue.clear()
        st.busy, st.picking = 0, set()
        for o in rows:
            lo = self.by_uuid.get(str(o.id))
            if lo is None:
                continue
            if o.status == "PICKING":
                st.busy += 1
                st.picking.add(lo.uuid)
                t0 = self.sec(o.picking_started_at) if o.picking_started_at else self.t()
                self.at(max(self.t(), t0 + lo.pick_s), self.finish_pick, sid, lo.uuid)
            else:
                st.queue.append(lo.uuid)
        self.try_pick(st)

    def restore(self) -> None:
        """After a driver restart: rebuild from Redis (order mapping) and the database (riders, picking)."""
        saved = self.redis.hgetall(self.orders_key)
        tape_by_id = {o.id: o for o in self.tape.orders}
        for k, v in saved.items():
            tid, d = k.decode(), orjson.loads(v)
            if "uuid" in d and tid in tape_by_id:
                o = tape_by_id[tid]
                self._remember(LiveOrder(tid, d["uuid"], d["store"], o.point_id, [tuple(x) for x in d["items"]],
                                         o.pick_s, o.handover_factor), d.get("outcome", "CONFIRMED"))
            elif "outcome" in d:
                self.outcome[tid] = d["outcome"]
        # an attempt answered with a refusal before the crash is recorded server-side with its key
        with self.sf() as s:
            keys = {k for k in s.execute(select(AuditLog.detail["idempotency_key"].astext).where(
                AuditLog.action == "order.refused", AuditLog.run_id == self.run_id)).scalars()}
        for o in self.tape.orders:
            if f"{self.run_id}:{o.id}" in keys and o.id not in self.outcome:
                self.outcome[o.id] = "REFUSED"
        t = self.t()
        for o in self.tape.orders:  # due attempts without an answer: send again with the SAME key (no duplicate)
            if o.t < t and o.id not in self.outcome:
                self.at(t, self.place_order, o)
        for rid in self.riders:
            self.reconcile_rider(rid)
        for sid in self.stores:
            self.reconcile_store(sid)

    # ------------------------------------------------------------ simulated positions (not GPS), throttled
    def _want_shape(self, prof: str, a: str, b: str) -> None:
        k = (prof, a, b)
        if k in self.shapes or k in self.shape_pending:
            return
        self.shape_pending.add(k)
        pa, pb = self.reg.get(a), self.reg.get(b)

        def fetch():
            try:
                sh = self.ctx.routing.shape(prof, pa, pb) if pa and pb else None
            except Exception:
                sh = None
            return [list(c) for c in sh.coords] if sh else [[pa.lat, pa.lng], [pb.lat, pb.lng]]

        def done(res, k=k):
            self.shape_pending.discard(k)
            if isinstance(res, list):
                self.shapes[k] = res
        fut = self.pool.submit(fetch)
        fut.add_done_callback(lambda f: self.done.put((lambda res, *_: done(res), (), f)))

    def position(self, r: RiderActor, t: float) -> tuple[float, float, str | None]:
        lg = r.leg
        if lg is not None and lg.version == r.leg_version:
            coords = self.shapes.get((lg.profile, lg.a, lg.b))
            if not coords:
                pa, pb = self.reg.get(lg.a), self.reg.get(lg.b)
                coords = [[pa.lat, pa.lng], [pb.lat, pb.lng]]
            lat, lng = _along(coords, lg.progress(t))
            return lat, lng, lg.kind
        p = self.reg.get(r.point) or GeoPoint(0, 0)
        return p.lat, p.lng, None

    def telemetry(self) -> None:
        t = self.t()
        pipe = self.redis.pipeline(transaction=False)
        sim_at = self.dt(t).isoformat()
        for r in self.riders.values():
            if self.is_manual("rider", r.id) or r.status == "OFF_DUTY":
                pipe.hdel(self.pos_key, r.id)
                continue
            lat, lng, leg = self.position(r, t)
            d = {"rider_id": r.id, "lat": round(lat, 6), "lng": round(lng, 6), "status": r.status, "leg": leg,
                 "order_id": r.order, "sim_at": sim_at, "run_id": self.run_id, "simulated": True}
            raw = orjson.dumps(d)
            pipe.hset(self.pos_key, r.id, raw)
            if leg is not None:
                pipe.xadd(E.RIDER_TELEMETRY, {"event": raw}, maxlen=20000, approximate=True)
        pipe.execute()

    def progress(self, lag: float) -> None:
        st = self.clock.state
        d = {**self.stats, "sim_t": round(self.t(), 1), "state": "finished" if self.finished else st.state,
             "timers": len(self.timers), "lag_s": round(lag, 1), "wall_at": time.time(),
             "answered": len(self.outcome), "orders_on_tape": len(self.tape.orders)}
        self.redis.hset(self.drv_key, mapping={k: orjson.dumps(v) for k, v in d.items()})

    # ------------------------------------------------------------ main loop
    def run(self) -> None:
        t0 = self.t()
        self.restore()
        self.schedule_tape(t0)
        hb = Heartbeat(self.ctx, "sim-driver", lambda: {"run_id": self.run_id, **self.stats}).start()
        if os.environ.get("SIM_AUTOSTART", "true") == "true" and self.clock.state.state == "paused" \
                and self.t() < self.tape.open_s:
            st, _ = self.api.cmd("ops", "ops", "/ops/sim/control", f"{self.run_id}:autostart",
                                 {"action": "resume", "run_id": self.run_id})
            log.info("autostart", status=st)
            self.clock.refresh()
        log.info("driver_started", run_id=self.run_id, tape=self.tape.sha256[:12], orders=len(self.tape.orders))
        tel_every = float(os.environ.get("SIM_TELEMETRY_WALL_S", "1.0"))
        last = {"poll": 0.0, "manual": 0.0, "tel": 0.0, "prog": 0.0}
        while not self.stop.is_set():
            st = self.clock.state
            if st.run_id != self.run_id or st.state == "resetting":
                log.info("run_changed_stopping", current=st.run_id)
                break
            self.drain()
            lag = 0.0
            if st.state == "running":
                t = self.t()
                while self.timers and self.timers[0][0] <= t:
                    tt, _, fn, args = heapq.heappop(self.timers)
                    lag = max(lag, t - tt)
                    try:
                        fn(*args)
                    except Exception as exc:
                        self.stats["errors"] += 1
                        log.error("timer_failed", fn=getattr(fn, "__name__", "?"), error=f"{type(exc).__name__}: {exc}")
            m = time.monotonic()
            try:
                if m - last["manual"] >= 1.0:
                    last["manual"] = m
                    self.refresh_manual()
                if st.state == "running" and m - last["poll"] >= 0.15:
                    last["poll"] = m
                    self.poll()
                if m - last["tel"] >= tel_every:
                    last["tel"] = m
                    self.telemetry()
                if m - last["prog"] >= 1.0:
                    last["prog"] = m
                    self.progress(lag)
            except Exception as exc:  # database or Redis restarting: keep going, try again next round
                self.stats["errors"] += 1
                log.warning("observe_failed", error=f"{type(exc).__name__}: {str(exc).splitlines()[0]}")
            time.sleep(0.02)
        hb.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)


def _along(coords: list, f: float) -> tuple[float, float]:
    """Point at fraction f of a polyline's length (simple equirectangular distances; fine inside a 10 km zone)."""
    if len(coords) == 1 or f <= 0:
        return coords[0][0], coords[0][1]
    if f >= 1:
        return coords[-1][0], coords[-1][1]
    seg = []
    total = 0.0
    for (a, b), (c, d) in zip(coords, coords[1:]):
        L = ((c - a) ** 2 + ((d - b) * 0.975) ** 2) ** 0.5
        seg.append(L)
        total += L
    target, acc = f * total, 0.0
    for i, L in enumerate(seg):
        if acc + L >= target and L > 0:
            u = (target - acc) / L
            (a, b), (c, d) = coords[i], coords[i + 1]
            return a + (c - a) * u, b + (d - b) * u
        acc += L
    return coords[-1][0], coords[-1][1]


def main():
    Driver().run()


if __name__ == "__main__":
    main()
