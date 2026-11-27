"""Safety Guard: every offer must pass it, and it is checked again on acceptance.

Limits are ASSUMED PROJECT LIMITS from configuration, not verified legal limits.
The guard fails closed: any error or missing data means no assignment.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.states import RiderStatus
from app.domain.work import WorkLedger


@dataclass(frozen=True)
class SafetyLimits:
    max_planning_speed_kmh: float
    max_continuous_work_s: float
    required_break_s: float
    max_shift_s: float
    caution_factor: float
    max_orders_per_trip: int = 1
    # Shared PLANNING safeguard (proposed in Step 3, needs approval; default 0 = off): plan offers to finish
    # this many seconds before the continuous-work limit, to absorb unpredictable travel delay.
    planning_reserve_s: float = 0.0


@dataclass(frozen=True)
class TripPlan:
    distance_km: float
    to_store_s: float
    wait_at_store_s: float
    to_customer_s: float
    handover_s: float
    orders: int = 1
    speed_cap_kmh: float | None = None  # condition-specific planning cap (dry/light 30, heavy 20)
    return_s: float = 0.0  # Step 3: ride back to the nearest store after handover (0 = no return leg)
    return_km: float = 0.0  # its distance; distance_km covers rider->store->customer only

    @property
    def estimate_s(self) -> float:
        return self.to_store_s + self.wait_at_store_s + self.to_customer_s + self.handover_s + self.return_s

    @property
    def moving_s(self) -> float:
        return self.to_store_s + self.to_customer_s + self.return_s

    @property
    def moving_km(self) -> float:
        return self.distance_km + self.return_km


@dataclass(frozen=True)
class GuardDecision:
    allowed: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)
    cautious_trip_s: float | None = None


def check(
    limits: SafetyLimits | None,
    ledger: WorkLedger | None,
    trip: TripPlan | None,
    now: datetime | None,
    *,
    phase: str,
    available_until: datetime | None = None,
) -> GuardDecision:
    """phase = "offer" (rider must be IDLE) or "accept" (rider BUSY holding this offer).
    available_until: the rider's scheduled shift end (Step 3); the cautious trip, return included, must end by then."""
    try:
        return _check(limits, ledger, trip, now, phase=phase, available_until=available_until)
    except Exception as exc:  # fail closed
        return GuardDecision(False, (f"guard_error: {type(exc).__name__}",))


def _check(limits, ledger, trip, now, *, phase, available_until=None) -> GuardDecision:
    if limits is None or ledger is None or trip is None or now is None:
        return GuardDecision(False, ("missing_data",))
    for v in (trip.distance_km, trip.to_store_s, trip.wait_at_store_s, trip.to_customer_s, trip.handover_s):
        if v is None or v != v or v < 0:  # None, NaN or negative
            return GuardDecision(False, ("invalid_trip_data",))

    reasons: list[str] = []
    expected = RiderStatus.IDLE if phase == "offer" else RiderStatus.BUSY
    if ledger.status == RiderStatus.ON_BREAK:
        reasons.append("on_break")
    elif ledger.status != expected:
        reasons.append(f"rider_not_{expected.value.lower()}")

    if trip.orders > limits.max_orders_per_trip:
        reasons.append("too_many_orders_per_trip")

    cap = limits.max_planning_speed_kmh
    if trip.speed_cap_kmh is not None:
        cap = min(cap, trip.speed_cap_kmh)
    for leg_km, leg_s in ((trip.distance_km, trip.to_store_s + trip.to_customer_s), (trip.return_km, trip.return_s)):
        if leg_s > 0:
            if leg_km / (leg_s / 3600.0) > cap + 1e-9:
                reasons.append("plan_exceeds_max_speed")
                break
        elif leg_km > 0:
            reasons.append("plan_exceeds_max_speed")
            break

    cautious = trip.estimate_s * limits.caution_factor
    work = ledger.current_work_seconds(now)
    shift = ledger.current_shift_seconds(now)
    if work + cautious > limits.max_continuous_work_s - limits.planning_reserve_s:
        reasons.append("would_exceed_continuous_work")
    if shift + cautious > limits.max_shift_s:
        reasons.append("would_exceed_shift")
    if available_until is not None and (available_until - now).total_seconds() < cautious:
        reasons.append("would_cross_shift_end")

    return GuardDecision(not reasons, tuple(reasons), cautious)


def active_trip_violations(limits: SafetyLimits, ledger: WorkLedger, now: datetime) -> list[str]:
    """Real elapsed time can push an active trip over a limit: report, never ask to speed up."""
    out = []
    if ledger.current_work_seconds(now) > limits.max_continuous_work_s:
        out.append("continuous_work_exceeded")
    if ledger.current_shift_seconds(now) > limits.max_shift_s:
        out.append("shift_exceeded")
    return out


def needs_break(limits: SafetyLimits, ledger: WorkLedger, now: datetime) -> bool:
    return ledger.current_work_seconds(now) >= limits.max_continuous_work_s


def shift_exhausted(limits: SafetyLimits, ledger: WorkLedger, now: datetime) -> bool:
    return ledger.current_shift_seconds(now) >= limits.max_shift_s
