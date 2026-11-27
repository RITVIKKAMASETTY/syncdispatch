"""Shared order-flow decisions used by BOTH the live services and the simulator (one copy of each rule).

* rank_stores      - store choice: lowest planned road time, then distance, then store ID
* select_rider     - baseline offer: walk candidates in policy order, first one that passes the Safety Guard
* break_due        - the shared, simple break policy (staggered, at a safe point, leaves time to finish safely)
* nearest_store    - where a baseline rider returns after a delivery (by road time)
Pure functions: no I/O, no clock reads, no randomness.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable, Sequence

from app.domain import safety_guard
from app.domain.safety_guard import GuardDecision, SafetyLimits, TripPlan
from app.domain.travel import TravelRules
from app.domain.work import WorkLedger
from app.ports import RiderCandidate


# ---------------------------------------------------------------- store choice

@dataclass(frozen=True)
class StoreOption:
    store_id: str
    planned_s: float
    distance_m: float


def rank_stores(options: Iterable[StoreOption]) -> list[StoreOption]:
    return sorted(options, key=lambda o: (o.planned_s, o.distance_m, o.store_id))


def nearest_store(options: Iterable[StoreOption]) -> StoreOption | None:
    ranked = rank_stores(options)
    return ranked[0] if ranked else None


# ---------------------------------------------------------------- full road trip (for the Safety Guard)

def plan_trip(rules: TravelRules, condition: str, now: datetime, base_to_store_s: float | None,
              dist_to_store_m: float | None, base_to_customer_s: float | None, dist_to_customer_m: float | None,
              pick_remaining_s: float, return_leg: tuple | None = None) -> TripPlan | None:
    """rider -> store (+ picking wait; overlap with travel counted once) -> customer + handover
    [+ return to the nearest store]. Each leg is adjusted for the condition at its own departure time.
    Returns None when required road data is missing (the Safety Guard then fails closed)."""
    if None in (base_to_store_s, dist_to_store_m, base_to_customer_s, dist_to_customer_m):
        return None
    to_store = rules.adjust(base_to_store_s, condition, now)
    wait = max(0.0, pick_remaining_s - to_store)
    to_cust = rules.adjust(base_to_customer_s, condition, now + timedelta(seconds=to_store + wait))
    handover = rules.handover_s(condition)
    ret_s = ret_km = 0.0
    if return_leg is not None:
        if return_leg[0] is None:
            return None
        ret_s = rules.adjust(return_leg[0], condition, now + timedelta(seconds=to_store + wait + to_cust + handover))
        ret_km = return_leg[1] / 1000
    return TripPlan(distance_km=(dist_to_store_m + dist_to_customer_m) / 1000, to_store_s=to_store,
                    wait_at_store_s=wait, to_customer_s=to_cust, handover_s=handover, orders=1,
                    speed_cap_kmh=rules.rule(condition).planning_speed_cap_kmh, return_s=ret_s, return_km=ret_km)


# ---------------------------------------------------------------- rider selection

@dataclass(frozen=True)
class Skip:
    reason: str


@dataclass(frozen=True)
class Evaluation:
    ledger: WorkLedger
    trip: TripPlan | None  # None = required data missing -> the guard fails closed
    available_until: datetime | None = None


@dataclass
class Selection:
    rider_id: str | None
    trip: TripPlan | None = None
    decision: GuardDecision | None = None
    blocked: dict[str, list[str]] = field(default_factory=dict)


def select_rider(ranked: Sequence[RiderCandidate], evaluate: Callable[[RiderCandidate], "Evaluation | Skip"],
                 limits: SafetyLimits, now: datetime) -> Selection:
    """Offer to the first candidate (in policy order) whose full road trip passes the Safety Guard."""
    blocked: dict[str, list[str]] = {}
    for cand in ranked:
        ev = evaluate(cand)
        if isinstance(ev, Skip):
            blocked[cand.rider_id] = [ev.reason]
            continue
        decision = safety_guard.check(limits, ev.ledger, ev.trip, now, phase="offer", available_until=ev.available_until)
        if decision.allowed:
            return Selection(cand.rider_id, ev.trip, decision, blocked)
        blocked[cand.rider_id] = list(decision.reasons)
    return Selection(None, None, None, blocked)


# ---------------------------------------------------------------- breaks

@dataclass(frozen=True)
class BreakPolicy:
    """ASSUMED shared policy. A rider takes the 30-minute break at a SAFE POINT (idle at a store) when
    (a) continuous work has reached their staggered planned break time, or
    (b) no further trip of typical cautious length could finish within the 4-hour limit (minus the planning reserve).
    It is skipped if the scheduled shift ends within the break (the rider goes off duty instead)."""
    typical_trip_cautious_s: float = 45 * 60


def break_due(policy: BreakPolicy, limits: SafetyLimits, ledger: WorkLedger, now: datetime,
              planned_break_after_s: float, shift_end: datetime | None) -> bool:
    work = ledger.current_work_seconds(now)
    if shift_end is not None and (shift_end - now).total_seconds() <= limits.required_break_s:
        return False
    if work >= planned_break_after_s:
        return True
    # the same planning limit as the Safety Guard (continuous-work limit minus the shared planning reserve)
    return work + policy.typical_trip_cautious_s > limits.max_continuous_work_s - limits.planning_reserve_s


def should_end_shift(limits: SafetyLimits, ledger: WorkLedger, now: datetime, shift_end: datetime) -> bool:
    """At a safe point: stop now if the shift is over, OR if a full break no longer fits before the shift ends
    and staying on duty (idle time counts as work) would cross the continuous-work or shift limit by then."""
    left = (shift_end - now).total_seconds()
    if left <= 0:
        return True
    if left <= limits.required_break_s:
        if ledger.current_work_seconds(now) + left > limits.max_continuous_work_s:
            return True
        if ledger.current_shift_seconds(now) + left > limits.max_shift_s:
            return True
    return False

