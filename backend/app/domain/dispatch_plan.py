"""Step 4 shared trip planning: solo and paired trips, added delay, batching rules, score, just-in-time release.

Pure functions (no I/O, no clock reads, no randomness). Inputs are PRESENT information only: planning estimates of
when a bag will be ready (never the hidden actual picking time), riders' planned free times and saved points,
base road values and the shared TravelRules / Safety Guard.

Times are seconds RELATIVE TO NOW unless stated. Score terms are in seconds-equivalent; lower is better:

  score(trip, rider) = w_delivery * sum_o predicted delivery time of o (attempt -> handover, seconds)
                     + w_late     * sum_o predicted lateness of o beyond the service window (seconds)
                     + w_busy     * rider busy time for the trip (start -> back at a store, incl. waiting, seconds)
                     + w_bag      * sum_o packed-bag wait (bag ready -> collected, seconds)
                     + w_rider_wait * rider wait at the store for the bag(s) (seconds)
                     + w_balance  * (rider work share - 0.5)        (work share = busy time / time on duty, 0..1)
                     + w_switch   * number of orders moved away from their previous tentative rider
  Delivery time already contains any waiting the customer feels; bag and rider waits are counted again on purpose
  with SMALL weights because they cost something else (bag quality, rider time). Weights live in
  sim/smart-dispatch.json (assumptions).

  Unassigned (wait) cost of a trip = sum_o [unassigned_base + w_age * order age + urgent_bonus if urgent], so waiting
  is never artificially cheap; urgent = predicted late, or a packed bag waiting longer than urgent_bag_wait_s.

  Just-in-time release = bag ready - rider travel to store - offer response - buffer  (offer when <= 0).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable, Sequence

from app.domain import safety_guard
from app.domain.flow import BreakPolicy, break_due, should_end_shift
from app.domain.safety_guard import GuardDecision, SafetyLimits, TripPlan
from app.domain.states import RiderStatus
from app.domain.travel import TravelRules
from app.domain.work import WorkLedger

EPS = 1e-6


@dataclass(frozen=True)
class OrderSnap:
    id: str
    store: str
    point: str
    age_s: float  # now - attempt time (known)
    ready_in_s: float  # ESTIMATE of seconds until the bag is packed (0 when packed)
    packed_for_s: float | None = None  # the bag has been packed this long (None = not packed yet)
    excluded: frozenset = frozenset()  # riders who declined / were blocked for this order (retry period)


@dataclass(frozen=True)
class RiderSnap:
    id: str
    free_in_s: float  # 0 = idle now; else planned end of current work (trip incl. return, or break)
    location: str  # where the rider is (idle) or will be when free (return store)
    idle: bool  # idle now and eligible for an offer now
    ledger: WorkLedger
    shift_end: datetime | None
    work_share: float = 0.5
    break_after_s: float | None = None


@dataclass(frozen=True)
class PlanCtx:
    now: datetime
    condition: str
    rules: TravelRules
    limits: SafetyLimits
    window_s: float
    leg: Callable[[str, str, str], tuple | None]  # (profile, a, b) -> (base s, m) | None
    return_leg: Callable[[str, str], tuple | None]  # (profile, point) -> base (s, m) to nearest store
    break_policy: BreakPolicy = field(default_factory=BreakPolicy)
    shortage: str = "NORMAL"  # Step 6 (v2): rider shortage level; v1 always NORMAL

    @property
    def profile(self) -> str:
        return self.rules.rule(self.condition).base_profile

    def planned(self, base_s: float, offset_s: float, dist_m: float = 0.0) -> float:
        """TravelRules.adjust, never faster than the condition's speed cap (Step 4 fix)."""
        t = self.rules.adjust(base_s, self.condition, self.now + timedelta(seconds=max(0.0, offset_s)))
        cap = self.rules.rule(self.condition).planning_speed_cap_kmh
        return max(t, dist_m / 1000 / (cap + 0.049) * 3600 if dist_m > 0 else 0.0)


@dataclass(frozen=True)
class TripCalc:
    rider: str
    store: str
    orders: tuple[str, ...]  # drop sequence
    start_s: float
    to_store_s: float
    arrive_s: float
    ready_s: float  # all bags expected ready
    leave_s: float
    completion: dict  # order -> seconds from now until handover done
    bag_wait_s: dict  # order -> expected wait of the packed bag for this rider
    rider_wait_s: float
    return_s: float
    end_s: float  # back at a store
    plan: TripPlan  # for the Safety Guard (times relative to the rider's start)

    @property
    def busy_s(self) -> float:
        return self.end_s - self.start_s

    @property
    def release_in_s(self) -> float:
        """Seconds until the offer should go out so the rider arrives as the bags become ready (JIT, before buffers)."""
        return self.ready_s - self.to_store_s - self.start_s


def plan_trip(ctx: PlanCtx, rider: RiderSnap, orders: Sequence[OrderSnap]) -> TripCalc | None:
    """Rider (from its free time and place) -> store -> drops in the given order -> nearest store.
    Each leg is planned with TravelRules at its own departure. None = road data missing (fails closed)."""
    if not orders:
        return None
    store = orders[0].store
    if any(o.store != store for o in orders):
        return None
    prof = ctx.profile
    start = max(0.0, rider.free_in_s)
    if rider.location == store:
        b_store = (0.0, 0.0)
    else:
        b_store = ctx.leg(prof, rider.location, store)
    if b_store is None:
        return None
    to_store = ctx.planned(b_store[0], start, b_store[1]) if b_store[0] or b_store[1] else 0.0
    arrive = start + to_store
    ready = max(o.ready_in_s for o in orders)
    leave = max(arrive, ready)
    t, prev, dist_m, drive = leave, store, 0.0, 0.0
    handover = ctx.rules.handover_s(ctx.condition)
    completion = {}
    for o in orders:
        b = (0.0, 0.0) if prev == o.point else ctx.leg(prof, prev, o.point)
        if b is None:
            return None
        d = ctx.planned(b[0], t, b[1]) if b[0] or b[1] else 0.0
        t += d
        drive += d
        dist_m += b[1]
        t += handover
        completion[o.id] = t
        prev = o.point
    ret = ctx.return_leg(prof, prev)
    if ret is None:
        return None
    ret_s = ctx.planned(ret[0], t, ret[1])
    end = t + ret_s
    plan = TripPlan(distance_km=(b_store[1] + dist_m) / 1000, to_store_s=to_store, wait_at_store_s=leave - arrive,
                    to_customer_s=drive, handover_s=handover * len(orders), orders=len(orders),
                    speed_cap_kmh=ctx.rules.rule(ctx.condition).planning_speed_cap_kmh, return_s=ret_s,
                    return_km=ret[1] / 1000)
    bag_wait = {o.id: max(0.0, leave - o.ready_in_s) for o in orders}
    return TripCalc(rider.id, store, tuple(o.id for o in orders), start, to_store, arrive, ready, leave, completion,
                    bag_wait, max(0.0, ready - arrive), ret_s, end, plan)


def guard(ctx: PlanCtx, rider: RiderSnap, calc: TripCalc) -> GuardDecision:
    """The shared Safety Guard. For a rider free later, the check runs at the rider's projected free time with work
    and shift time accrued until then; a rider who would have to take a break or end the shift first is not
    eligible (breaks and shift ends are never delayed)."""
    if rider.idle and rider.free_in_s <= EPS:
        return safety_guard.check(ctx.limits, rider.ledger, calc.plan, ctx.now, phase="offer",
                                  available_until=rider.shift_end)
    at = ctx.now + timedelta(seconds=rider.free_in_s)
    led = rider.ledger
    proj = WorkLedger(status=RiderStatus.IDLE, shift_date=led.shift_date,
                      shift_seconds=led.current_shift_seconds(ctx.now) + rider.free_in_s,
                      work_seconds=led.current_work_seconds(ctx.now) + rider.free_in_s,
                      segment_started_at=at, break_required=led.break_required)
    if led.status == RiderStatus.ON_BREAK:  # a full break resets continuous work when it ends
        proj = replace(proj, work_seconds=0.0, shift_seconds=led.current_shift_seconds(ctx.now) + rider.free_in_s)
    if rider.shift_end is not None and should_end_shift(ctx.limits, proj, at, rider.shift_end):
        return GuardDecision(False, ("shift_ends_first",))
    if rider.break_after_s is not None and break_due(ctx.break_policy, ctx.limits, proj, at, rider.break_after_s,
                                                     rider.shift_end):
        return GuardDecision(False, ("break_due_first",))
    return safety_guard.check(ctx.limits, proj, calc.plan, at, phase="offer", available_until=rider.shift_end)


# ---------------------------------------------------------------- batching

@dataclass(frozen=True)
class PairCheck:
    ok: bool
    reason: str
    added_delay_s: dict
    saving_s: float


def check_pair(ctx: PlanCtx, cfg: dict, pair: TripCalc, solos: dict, orders: dict) -> PairCheck:
    """Safe-batching rules (Step 4):
    * at most 2 orders, same store; no new batch in heavy rain; per-condition added-delay limit for EACH order,
      added delay = completion in the pair - completion if this rider delivered that order alone as soon as order
      and rider are ready (waiting for the other bag included);
    * a pair never turns an order predicted on time alone into one predicted late;
    * a packed bag is not held more than the hold limit just to pair it;
    * pairing saves at least min_saving_s of rider time versus the two solo trips (waiting and returns included)."""
    b = cfg["batching"]
    limit = b["max_added_delay_s"].get(ctx.condition)
    if limit is None:
        return PairCheck(False, "no_batching_in_" + ctx.condition.lower(), {}, 0.0)
    if len(pair.orders) > cfg.get("max_orders_per_trip", 2):
        return PairCheck(False, "too_many_orders", {}, 0.0)
    if len({orders[o].store for o in pair.orders}) != 1:
        return PairCheck(False, "mixed_stores", {}, 0.0)
    added = {}
    for oid in pair.orders:
        s = solos[oid]
        added[oid] = pair.completion[oid] - s.completion[oid]
        if added[oid] > limit + EPS:
            return PairCheck(False, "added_delay_over_limit", added, 0.0)
        age = orders[oid].age_s
        if age + s.completion[oid] <= ctx.window_s + EPS and age + pair.completion[oid] > ctx.window_s + EPS:
            return PairCheck(False, "turns_on_time_into_late", added, 0.0)
        if pair.leave_s - s.leave_s > b["packed_hold_limit_s"] + EPS and orders[oid].ready_in_s <= s.leave_s:
            return PairCheck(False, "packed_bag_held_too_long", added, 0.0)
    saving = sum(solos[o].busy_s for o in pair.orders) - pair.busy_s
    if saving < b["min_saving_s"] - EPS:
        return PairCheck(False, "saving_below_minimum", added, saving)
    return PairCheck(True, "ok", added, saving)


# ---------------------------------------------------------------- score and waiting cost

def score(cfg: dict, ctx: PlanCtx, calc: TripCalc, orders: dict, rider: RiderSnap, tentative: dict) -> tuple[float, dict]:
    w = cfg["score"]
    delivery = sum(orders[o].age_s + calc.completion[o] for o in calc.orders)
    late = sum(max(0.0, orders[o].age_s + calc.completion[o] - ctx.window_s) for o in calc.orders)
    bag = sum(calc.bag_wait_s.values())
    switch = sum(1 for o in calc.orders if tentative.get(o) not in (None, rider.id))
    balance = rider.work_share - 0.5
    parts = {"delivery_s": delivery, "late_s": late, "busy_s": calc.busy_s, "bag_wait_s": bag,
             "rider_wait_s": calc.rider_wait_s, "balance": round(balance, 4), "switches": switch}
    total = (w["w_delivery"] * delivery + w["w_late"] * late + w["w_busy"] * calc.busy_s + w["w_bag_wait"] * bag
             + w["w_rider_wait"] * calc.rider_wait_s + w["w_balance"] * balance + w["w_switch"] * switch)
    return total, parts


def urgent(cfg: dict, ctx: PlanCtx, o: OrderSnap, best_completion_s: float | None) -> bool:
    p = cfg["priority"]
    if o.packed_for_s is not None and o.packed_for_s > p["urgent_bag_wait_s"]:
        return True
    return best_completion_s is not None and o.age_s + best_completion_s > ctx.window_s


def wait_cost(cfg: dict, o: OrderSnap, is_urgent: bool) -> float:
    p = cfg["priority"]
    return p["unassigned_base"] + p["w_age_per_s"] * o.age_s + (p["urgent_bonus"] if is_urgent else 0.0)


def wait_cost_shortage(cfg: dict, ctx: PlanCtx, o: OrderSnap, is_urgent: bool, best_completion_s: float | None) -> float:
    """Step 6 proposed priority during SHORTAGE / CRITICAL: accepted orders that are late or packed over 10 minutes
    come first, oldest first (only when a safe trip exists - otherwise no cell exists to take); then least spare
    time (service window - age - best completion). Larger cost = more important to serve now."""
    p = cfg["priority"]
    late = o.age_s > ctx.window_s
    packed_long = o.packed_for_s is not None and o.packed_for_s > p.get("shortage_packed_s", 600)
    base = p["unassigned_base"] + (p["urgent_bonus"] if (late or packed_long) else 0.0)
    if late or packed_long:
        return base + p["w_age_per_s"] * o.age_s
    spare = ctx.window_s - o.age_s - (best_completion_s if best_completion_s is not None else 0.0)
    return base + p["w_age_per_s"] * max(0.0, ctx.window_s - spare) + (p["urgent_bonus"] / 2 if is_urgent else 0.0)


def release_due(cfg: dict, calc: TripCalc, rider: RiderSnap, jit: bool) -> bool:
    """Firm offers only to a rider who is idle now. With just-in-time assignment the offer waits until
    bag ready - travel to store - expected response - buffer has arrived."""
    if not rider.idle or rider.free_in_s > EPS:
        return False
    if not jit:
        return True
    j = cfg["just_in_time"]
    return calc.ready_s - calc.to_store_s - j["offer_response_s"] - j["buffer_s"] <= EPS
