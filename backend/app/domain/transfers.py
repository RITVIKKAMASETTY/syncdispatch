"""Step 6 stock transfers (ruleset v2, extra). Pure rules. Transfers prevent FUTURE shortages; they never replace
immediate recovery.

Per SKU and store, every 15 minutes and after a low-stock alert:
    need  = demand before next restock + safety stock - unreserved - incoming due in time
    spare = unreserved + incoming due in time - demand before the sender's restock - safety stock
    qty   = min(need, spare, vehicle space), rounded DOWN to the pack size; skip if <= 0
Timing: approval + packing + vehicle wait + travel + shelving must finish before the shortage starts, and a normal
restock must be too late. Benefit (orders saved x value) must beat handling + travel (+ expiry) cost.
Choice: earliest shortage first; then best net benefit; spare is updated before the next choice.

Worked example (test): A has 20, expects 40, safety 5 -> need 25. B has 80, expects 40, safety 10 -> spare 30.
Move 25. At 20 units/hour A runs out in about 1 hour, so a 40-minute transfer arrives in time.

Flow: SUGGESTED -> APPROVED (recheck + version check) -> RESERVED -> IN_TRANSIT -> RECEIVED (shelved).
Sender stock leaves at dispatch; receiver stock is added only when received. Cancel before dispatch releases the
reservation; after dispatch the load is tracked until received or returned.
"""
from __future__ import annotations

from dataclasses import dataclass

STATES = ("SUGGESTED", "APPROVED", "RESERVED", "IN_TRANSIT", "RECEIVED", "CANCELLED", "RETURNED")
TRANSITIONS = {
    "SUGGESTED": {"APPROVED", "CANCELLED"},
    "APPROVED": {"RESERVED", "CANCELLED"},
    "RESERVED": {"IN_TRANSIT", "CANCELLED"},
    "IN_TRANSIT": {"RECEIVED", "RETURNED"},
    "RECEIVED": set(), "CANCELLED": set(), "RETURNED": set(),
}


def can_move(frm: str, to: str) -> bool:
    return to in TRANSITIONS.get(frm, set())


@dataclass(frozen=True)
class SkuPosition:
    store_id: str
    sku: str
    unreserved: int  # on_hand - reserved (blocked / unreleased / in-transit stock is NOT available)
    incoming_in_time: int  # restock / transfers due before they are needed
    demand_until_restock: float  # expected units sold before this store's next restock
    rate_per_s: float  # expected units per second (for the time of the shortage)
    safety: int
    restock_in_s: float | None  # seconds until the next normal restock (None = none today)


def need(p: SkuPosition) -> float:
    return p.demand_until_restock + p.safety - p.unreserved - p.incoming_in_time


def spare(p: SkuPosition) -> float:
    return p.unreserved + p.incoming_in_time - p.demand_until_restock - p.safety


def shortage_in_s(p: SkuPosition) -> float | None:
    """When the receiver runs out (stock incl. incoming in time, at the expected rate)."""
    have = p.unreserved + p.incoming_in_time
    if p.rate_per_s <= 0:
        return None
    return max(0.0, have / p.rate_per_s)


def quantity(n: float, s: float, space: int, pack: int) -> int:
    q = int(min(n, s, space))
    q -= q % max(1, pack)
    return max(0, q)


@dataclass(frozen=True)
class TransferCosts:
    approval_s: float
    packing_s: float
    vehicle_wait_s: float
    shelving_s: float
    handling_cost: float
    cost_per_km: float
    value_per_unit_saved: float


@dataclass(frozen=True)
class Proposal:
    sku: str
    frm: str
    to: str
    qty: int
    arrive_in_s: float
    shortage_in_s: float | None
    benefit: float
    cost: float
    reasons: tuple[str, ...]

    @property
    def net(self) -> float:
        return self.benefit - self.cost


def plan(positions: dict[tuple[str, str], SkuPosition], travel, costs: TransferCosts, vehicle_space: int,
         pack: int) -> list[Proposal]:
    """travel(frm, to) -> (seconds, metres) for the stock vehicle under current rules (None = no safe route)."""
    left = {k: spare(p) for k, p in positions.items()}
    receivers = []
    for (st, sku), p in positions.items():
        n = need(p)
        if n <= 0:
            continue
        sh = shortage_in_s(p)
        if p.restock_in_s is not None and sh is not None and p.restock_in_s <= sh:
            continue  # the normal restock arrives in time
        receivers.append((sh if sh is not None else float("inf"), st, sku, n))
    out: list[Proposal] = []
    space = vehicle_space
    for sh, st, sku, n in sorted(receivers):  # earliest shortage first
        best = None
        for (frm, sku2), _p in sorted(positions.items()):
            if sku2 != sku or frm == st or left[(frm, sku)] <= 0:
                continue
            q = quantity(n, left[(frm, sku)], space, pack)
            if q <= 0:
                continue
            tr = travel(frm, st)
            if tr is None:
                continue
            arrive = costs.approval_s + costs.packing_s + costs.vehicle_wait_s + tr[0] + costs.shelving_s
            if sh is not None and arrive > sh:
                continue  # would arrive after the shortage starts
            cost = costs.handling_cost + costs.cost_per_km * tr[1] / 1000
            benefit = costs.value_per_unit_saved * q
            prop = Proposal(sku, frm, st, q, arrive, sh, benefit, cost,
                            (f"need {n:.0f}", f"spare at {frm} {left[(frm, sku)]:.0f}", f"arrives in {arrive / 60:.0f} min",
                             "before the shortage" if sh is not None else "no shortage time"))
            if prop.net > 0 and (best is None or (prop.net, -prop.arrive_in_s) > (best.net, -best.arrive_in_s)):
                best = prop
        if best is not None:
            out.append(best)
            left[(best.frm, sku)] -= best.qty  # update spare before the next choice
            space -= best.qty
            if space <= 0:
                break
    return out
