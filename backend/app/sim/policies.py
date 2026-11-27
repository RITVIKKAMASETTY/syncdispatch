"""Dispatch policies for the simulator, and the read-only view they get.

A policy sees ONLY the present (PolicyView): the current time and travel condition, the order waiting for a
rider, the eligible riders (with their work ledgers and saved points) and base road data for planning. It has
no reference to the scenario tape, future orders, future restocks or hidden values (actual picking times,
handover times, travel variation). Decisions go through the SHARED rules in app/domain (flow.plan_trip,
flow.select_rider -> safety_guard.check); a policy only decides the ORDER in which riders are tried.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.domain.dispatch_policy import LongestIdlePolicy
from app.domain.flow import Evaluation, Selection, Skip, plan_trip, select_rider
from app.domain.safety_guard import SafetyLimits
from app.domain.travel import TravelRules
from app.domain.work import WorkLedger
from app.ports import GeoPoint, RiderCandidate


@dataclass(frozen=True)
class CandidateView:
    rider_id: str
    idle_since: datetime | None
    point_id: str
    ledger: WorkLedger
    shift_end: datetime


@dataclass(frozen=True)
class OrderView:
    id: str
    store_id: str
    point_id: str
    pick_remaining_est_s: float  # planning ESTIMATE (no hidden actual picking time)


@dataclass(frozen=True)
class PolicyView:
    now: datetime
    condition: str
    rules: TravelRules
    limits: SafetyLimits
    order: OrderView
    candidates: tuple[CandidateView, ...]
    leg: Callable[[str, str, str], tuple | None]  # (profile, from point, to point) -> (base s, m) | None
    return_leg: Callable[[str, str], tuple | None]  # (profile, from point) -> base (s, m) to nearest store


class BaselinePolicy:
    """Step 1-3 baseline: longest-idle eligible rider, one order per trip, no demand-based positioning."""
    name = "baseline"

    def rank(self, v: PolicyView) -> list[RiderCandidate]:
        return LongestIdlePolicy().rank(RiderCandidate(c.rider_id, c.idle_since, GeoPoint(0.0, 0.0, c.point_id))
                                        for c in v.candidates)

    def choose(self, v: PolicyView) -> Selection:
        profile = v.rules.rule(v.condition).base_profile
        cust = v.leg(profile, v.order.store_id, v.order.point_id)
        ret = v.return_leg(profile, v.order.point_id)
        by_id = {c.rider_id: c for c in v.candidates}

        def evaluate(cand: RiderCandidate):
            c = by_id[cand.rider_id]
            to_store = (0.0, 0.0) if c.point_id == v.order.store_id else v.leg(profile, c.point_id, v.order.store_id)
            if to_store is None or cust is None:
                return Skip("no_route")
            trip = plan_trip(v.rules, v.condition, v.now, to_store[0], to_store[1], cust[0], cust[1],
                             v.order.pick_remaining_est_s, ret)
            return Evaluation(c.ledger, trip, c.shift_end)

        return select_rider(self.rank(v), evaluate, v.limits, v.now)


class NearestFirstTestPolicy(BaselinePolicy):
    """TEST ONLY: tries the rider with the shortest road time to the store first (same safety rules).
    Used to prove that a different policy changes choices but not orders, picking, weather or travel draws."""
    name = "test-nearest"

    def rank(self, v: PolicyView) -> list[RiderCandidate]:
        profile = v.rules.rule(v.condition).base_profile

        def key(c: CandidateView):
            leg = (0.0, 0.0) if c.point_id == v.order.store_id else v.leg(profile, c.point_id, v.order.store_id)
            return (leg[0] if leg else float("inf"), c.rider_id)
        return [RiderCandidate(c.rider_id, c.idle_since, GeoPoint(0.0, 0.0, c.point_id))
                for c in sorted(v.candidates, key=key)]


POLICIES = {"baseline": BaselinePolicy, "test-nearest": NearestFirstTestPolicy}
