"""Step 6 intake rule (ruleset v2): the v1 capacity decision plus rain and shortage levels. Pure; both policies.

    rain SEVERE                                -> no immediate delivery
    shortage CRITICAL for this store           -> no immediate delivery (affected orders paused)
    shortage SHORTAGE                          -> refusal threshold tightened to shortage_intake_max_load
    otherwise the v1 capacity rule (70 % / 85 % / feasible safe rider / capacity ETA <= 30 min)

When the immediate order is not accepted, an UNCONFIRMED later slot is offered if one fits (projected load in that
slot <= later_slot_max_load), otherwise intake PAUSES for this order. Later slots are never delivered in this
project: a customer who takes one is recorded as DEFERRED (final, never on time).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from app.domain.capacity import CapacityOutcome, CapacityResult, RiderWindow, available_seconds, clip


@dataclass(frozen=True)
class IntakeRules:
    accept_max: float = 0.70
    warn_max: float = 0.85
    later_slot_s: float = 1800.0
    later_slots: int = 4
    later_slot_max_load: float = 0.70

    @classmethod
    def from_config(cls, c: dict) -> "IntakeRules":
        return cls(float(c["accept_max"]), float(c["warn_max"]), float(c["later_slot_s"]), int(c["later_slots"]),
                   float(c["later_slot_max_load"]))


@dataclass(frozen=True)
class IntakeDecision:
    outcome: str  # ACCEPT | ACCEPT_WARNING | LATER_SLOT | PAUSED
    reasons: tuple[str, ...]
    later_slot_start_s: float | None = None  # seconds from now
    later_slot_load: float | None = None
    capacity: CapacityResult | None = None

    @property
    def accepted(self) -> bool:
        return self.outcome in ("ACCEPT", "ACCEPT_WARNING")


def slot_loads(rules: IntakeRules, riders: Sequence[RiderWindow], committed_s: float, new_trip_s: float,
               window_s: float) -> list[tuple[float, float | None]]:
    """Projected load of each later slot [o, o + window): committed work still left at o plus the new trip, over the
    rider-seconds available then. ESTIMATE: committed work is worked off at the average number of riders available
    in the current window."""
    out = []
    rate = available_seconds(riders, window_s) / window_s if window_s > 0 else 0.0
    for k in range(1, rules.later_slots + 1):
        o = k * rules.later_slot_s
        shifted = [RiderWindow(r.rider_id, tuple((a - o, b - o) for a, b in r.available_spans), 0.0, r.limit_at_s - o,
                               r.location) for r in riders]
        avail = available_seconds(shifted, window_s)
        left = max(0.0, committed_s - o * rate)
        load = None if avail <= 0 else (left + clip(0.0, new_trip_s, window_s)) / avail
        out.append((o, None if load is None else round(load, 6)))
    return out


def decide(rules: IntakeRules, cap: CapacityResult, rain_level: str, shortage_level: str,
           store_critical: bool, slots: Sequence[tuple[float, float | None]],
           shortage_intake_max_load: float) -> IntakeDecision:
    reasons = list(cap.reasons)
    immediate = cap.outcome != CapacityOutcome.REFUSED_CAPACITY
    if rain_level == "SEVERE":
        immediate = False
        reasons.append("severe_rain_no_immediate_delivery")
    if store_critical or shortage_level == "CRITICAL":
        immediate = False
        reasons.append("rider_shortage_critical")
    elif shortage_level == "SHORTAGE" and cap.load is not None and cap.load > min(rules.warn_max, shortage_intake_max_load):
        immediate = False
        reasons.append("shortage_intake_limit")
    if immediate:
        out = "ACCEPT_WARNING" if cap.outcome == CapacityOutcome.ACCEPT_WARNING else "ACCEPT"
        return IntakeDecision(out, tuple(reasons), capacity=cap)
    for start, load in slots:
        if load is not None and load <= rules.later_slot_max_load:
            return IntakeDecision("LATER_SLOT", tuple(reasons), start, load, cap)
    return IntakeDecision("PAUSED", tuple(reasons) + ("no_later_slot_fits",), capacity=cap)
