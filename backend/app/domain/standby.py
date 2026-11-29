"""Step 5 rider standby advice (pure; shared by the benchmark engine and the live forecast service).

Where should FREE riders wait? In this step the waiting points are the stores.
  need(store)  = ceil(expected pickups in the window / planned orders per trip)   (1 order per trip in heavy rain)
                 checked per 5-minute slice too, so a rider due back late never covers an early pickup
  gap(store)   = max over slices of (need by slice end - riders counted by slice end); each rider counted ONCE, at the
                 store where they will be free (waiting there, heading there, or due back there)
  one slot per missing rider; free riders are matched to slots or to "stay" with linear_sum_assignment on net benefit
  = slot value (expected rider-waiting saved) - travel time - distance cost; a move happens only above a threshold.
Advice is never an order (declining has no penalty). It cannot guarantee a free rider during a peak.
Example (test 7): 12 expected pickups at 1.5 orders per trip need 8 riders; with 5 counted riders the gap is 3.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment


def need(expected_pickups: float, orders_per_trip: float) -> int:
    return 0 if expected_pickups <= 0 else math.ceil(round(expected_pickups / max(orders_per_trip, 1.0), 9))


@dataclass(frozen=True)
class Counted:
    rider_id: str
    store: str
    ready_in_s: float  # 0 = waiting there now


def gaps(expected: dict, counted: list[Counted], orders_per_trip: float, window_s: float, slice_s: float) -> dict:
    """expected: store -> pickups in the window (assumed spread evenly). Each rider appears once in `counted`."""
    out = {}
    slices = [slice_s * (i + 1) for i in range(int(window_s // slice_s))] or [window_s]
    for st, e in expected.items():
        g = 0
        for end in slices:
            n = need(e * end / window_s, orders_per_trip)
            have = sum(1 for c in counted if c.store == st and c.ready_in_s <= end)
            g = max(g, n - have)
        out[st] = max(0, g)
    return out


@dataclass(frozen=True)
class Move:
    rider_id: str
    store: str
    travel_s: float
    distance_m: float
    net_benefit_s: float


def plan_moves(free: list[tuple[str, str]], gap: dict, travel, cfg: dict, safe) -> list[Move]:
    """free: [(rider id, current store)]; travel(a, b) -> (planned s, m) | None; safe(rider, store, s, m) -> bool.
    Returns the moves with net benefit above the threshold (deterministic: sorted inputs, fixed tie-breaks)."""
    slots = [st for st in sorted(gap) for _ in range(gap[st])]
    free = sorted(free)
    if not slots or not free:
        return []
    value = cfg.get("slot_value_s", 300.0)
    w, km_cost, thr = cfg["travel_cost_weight"], cfg["km_cost_s_per_km"], cfg["min_net_benefit_s"]
    n_f, n_s = len(free), len(slots)
    big = 1e9
    m = np.full((n_f, n_s + n_f), big)
    info = {}
    for i, (rid, here) in enumerate(free):
        m[i, n_s + i] = 0.0  # stay here (or take the normal return)
        for j, st in enumerate(slots):
            if st == here:
                continue
            leg = travel(here, st)
            if leg is None or not safe(rid, st, leg[0], leg[1]):
                continue
            net = value - w * leg[0] - km_cost * leg[1] / 1000
            if net >= thr:
                m[i, j] = -net
                info[(i, j)] = (leg, net)
    rows, cols = linear_sum_assignment(m)
    out = []
    for i, j in zip(rows, cols):
        if j < n_s and (i, j) in info:
            (s, d), net = info[(i, j)]
            out.append(Move(free[i][0], slots[j], s, d, net))
    return sorted(out, key=lambda x: x.rider_id)


def message(store_name: str, travel_s: float) -> str:
    return (f"Suggested: wait near {store_name}, about {max(1, round(travel_s / 60))} minutes away. "
            "More orders are expected there. This is only a suggestion; declining has no penalty.")
