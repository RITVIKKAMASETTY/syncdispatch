"""Shared capacity limit (Step 3). Pure: callers gather the numbers; one rule for every policy.

For the next WINDOW (default 30 minutes):

    load = (committed trip minutes + new trip minutes) / safe available rider-minutes

* Only minutes inside the window count.
* Committed work = remaining legs of trips already assigned (to store, waiting, delivery, handover, return)
  plus the estimated trips of accepted orders still waiting for a rider.
* Available rider-minutes exclude breaks and time outside a rider's shift or past their safety limits.

Decision (defaults, configurable):
    load <= 70 %                          -> ACCEPT
    70 % < load <= 85 %                   -> ACCEPT_WARNING
    load > 85 %, or no safe feasible trip,
    or quoted ETA > 30 minutes            -> REFUSED_CAPACITY  (immediate order not accepted)
"Feasible" = some safe rider can complete the trip after their already committed work.
A clearly labelled STRESS-ONLY setting (scenario S6) bypasses the capacity limit entirely (load, feasibility
and quote); it never bypasses the Safety Guard, which still decides every offer.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Sequence


class CapacityOutcome(StrEnum):
    ACCEPT = "ACCEPT"
    ACCEPT_WARNING = "ACCEPT_WARNING"
    REFUSED_CAPACITY = "REFUSED_CAPACITY"


@dataclass(frozen=True)
class CapacityRules:
    window_s: float = 1800.0
    accept_max: float = 0.70
    warn_max: float = 0.85
    max_quote_s: float = 1800.0
    stress_bypass: bool = False  # S6 stress test ONLY: capacity limit off; the Safety Guard still applies


@dataclass(frozen=True)
class RiderWindow:
    """One rider, times in seconds relative to NOW."""
    rider_id: str
    available_spans: tuple[tuple[float, float], ...]  # on duty, not on break, within limits (may extend past window)
    free_at_s: float  # when already committed work (incl. return) ends; 0 if idle now
    limit_at_s: float  # earliest of scheduled shift end / continuous-work / shift limit (as seen now)
    location: str  # where the rider will be when free (a store or point id)


@dataclass(frozen=True)
class NewTrip:
    store: str
    pick_ready_s: float  # when the order is expected to be packed (queue wait + picking estimate)
    to_customer_s: float
    handover_s: float
    return_s: float
    return_to: str  # nearest store to the customer (where the rider ends up)
    caution_factor: float = 1.25

    def duration_after_store_s(self) -> float:
        return self.to_customer_s + self.handover_s + self.return_s


@dataclass(frozen=True)
class CapacityResult:
    outcome: CapacityOutcome
    load: float | None
    committed_s: float
    new_trip_s: float
    available_s: float
    feasible_rider: str | None
    quoted_eta_s: float | None  # seconds from now until the quoted delivery
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RiderSnapshot:
    """What a caller knows about one rider NOW (times in seconds relative to now). Only information visible at
    this moment: a rider whose shift has not started yet counts as scheduled (an absence is unknown until then)."""
    rider_id: str
    status: str | None  # IDLE | BUSY | RETURNING | ON_BREAK, or None = shift not started yet
    start_s: float  # scheduled shift start (<= 0 once started)
    end_s: float  # scheduled shift end
    busy_until_s: float  # BUSY / RETURNING: planned end of committed work (incl. the return ride)
    break_end_s: float | None  # ON_BREAK: when the break ends
    location: str  # where the rider is now (or will be when free: the return store)
    work_s: float | None  # continuous work so far (None before the shift starts)
    shift_s: float | None  # shift time so far
    break_after_s: float | None  # staggered planned break (shared break policy)


def rider_window(limits, window_s: float, r: RiderSnapshot) -> tuple[RiderWindow, float]:
    """The ONE rule turning a rider snapshot into available spans, free time and limit (simulator and live).
    Returns (window, committed seconds of this rider's current work inside the capacity window).
    `limits` is a SafetyLimits (continuous work, required break, shift, planning reserve)."""
    start = max(0.0, r.start_s)
    end = r.end_s
    spans: tuple[tuple[float, float], ...] = ((start, end),)
    if r.status == "ON_BREAK" and r.break_end_s is not None:
        spans = ((max(start, r.break_end_s), end),)
    elif r.work_s is not None and r.break_after_s is not None:  # a predicted break inside the window is not available
        b0 = max(r.busy_until_s if r.status in ("BUSY", "RETURNING") else 0.0, r.break_after_s - r.work_s)
        if b0 < window_s:
            spans = ((start, min(end, max(start, b0))), (b0 + limits.required_break_s, end))
    committed = 0.0
    if r.status in ("BUSY", "RETURNING"):
        free_at = max(0.0, r.busy_until_s)
        committed = clip(0.0, free_at, window_s)
    elif r.status == "ON_BREAK":
        free_at = max(0.0, r.break_end_s or 0.0)
    elif r.status == "IDLE":
        free_at = 0.0
    else:  # not started yet
        free_at = start
    if r.work_s is not None and r.status != "ON_BREAK":
        work_left = limits.max_continuous_work_s - limits.planning_reserve_s - r.work_s
        shift_left = limits.max_shift_s - (r.shift_s or 0.0)
    else:
        work_left = limits.max_continuous_work_s + free_at
        shift_left = limits.max_shift_s - (r.shift_s or 0.0)
    return RiderWindow(r.rider_id, spans, free_at, min(end, work_left, shift_left), r.location), committed


def clip(start: float, end: float, window: float) -> float:
    """Length of [start, end) inside [0, window)."""
    return max(0.0, min(end, window) - max(start, 0.0))


def available_seconds(riders: Sequence[RiderWindow], window: float) -> float:
    return sum(clip(a, b, window) for r in riders for a, b in r.available_spans)


def _first_start(r: RiderWindow, free_at: float) -> float | None:
    for a, b in r.available_spans:
        if b > free_at:
            return max(free_at, a)
    return None


def earliest_feasible(riders: Sequence[RiderWindow], trip: NewTrip, travel: Callable[[str, str], float | None],
                      queued: Sequence[NewTrip] = ()) -> tuple[str | None, float | None]:
    """Who can deliver `trip` soonest, safely, AFTER committed work - including the accepted orders still waiting
    for a rider, which are served first in queue order (greedy: each goes to the rider who could deliver it
    soonest). Returns (rider, delivery time in seconds from now) or (None, None)."""
    state = {r.rider_id: [r.free_at_s, r.location] for r in riders}
    by_id = {r.rider_id: r for r in riders}

    def best_for(t: NewTrip):
        best = None
        for r in riders:
            free_at, loc = state[r.rider_id]
            start = _first_start(r, free_at)
            to_store = travel(loc, t.store)
            if start is None or to_store is None:
                continue  # unavailable or no road data: fail closed for this rider
            leave = max(start + to_store, t.pick_ready_s)
            done = leave + t.duration_after_store_s()
            if start + (done - start) * t.caution_factor > r.limit_at_s:
                continue
            key = (leave + t.to_customer_s + t.handover_s, r.rider_id)
            if best is None or key < best[0]:
                best = (key, done)
        return best

    for q in queued:
        b = best_for(q)
        if b is not None:
            state[b[0][1]] = [b[1], q.return_to]
    b = best_for(trip)
    _ = by_id
    return (b[0][1], b[0][0]) if b else (None, None)


def decide(rules: CapacityRules, riders: Sequence[RiderWindow], committed_s: float, trip: NewTrip,
           new_trip_estimate_s: float, travel: Callable[[str, str], float | None],
           queued: Sequence[NewTrip] = ()) -> CapacityResult:
    w = rules.window_s
    available = available_seconds(riders, w)
    new_in_window = clip(0.0, new_trip_estimate_s, w)
    committed = max(0.0, committed_s)
    load = None if available <= 0 else (committed + new_in_window) / available
    if rules.stress_bypass:
        rider, eta = None, None  # stress-only: not computed (the limit is bypassed; safety still decides offers)
    else:
        rider, eta = earliest_feasible(riders, trip, travel, queued)
    reasons = []
    if rider is None and not rules.stress_bypass:
        reasons.append("no_safe_feasible_trip")
    if eta is not None and eta > rules.max_quote_s:
        reasons.append("quoted_eta_over_limit")
    if load is None:
        reasons.append("no_available_rider_minutes")
    elif load > rules.warn_max:
        reasons.append("load_over_limit")
    if rules.stress_bypass:
        outcome = CapacityOutcome.ACCEPT  # stress-only: reasons are kept for the record, nothing is refused
    elif reasons:
        outcome = CapacityOutcome.REFUSED_CAPACITY
    elif load is not None and load > rules.accept_max:
        outcome = CapacityOutcome.ACCEPT_WARNING
    else:
        outcome = CapacityOutcome.ACCEPT
    return CapacityResult(outcome, None if load is None else round(load, 6), committed, new_in_window, available,
                          rider, eta, tuple(reasons))
