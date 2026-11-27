"""Baseline ETA.

ETA = now + max(remaining picking estimate, remaining rider arrival) + travel to customer + handover.
Before assignment the rider arrival is an assumed constant and the ETA is labelled "estimate".
After collection, ETA = collected_at + travel to customer + handover.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from app.ports import EtaInput, EtaResult


@dataclass(frozen=True)
class BaselineEtaEstimator:
    pick_s: float = 180.0
    handover_s: float = 60.0
    assumed_arrival_s: float = 180.0

    def estimate(self, inp: EtaInput) -> EtaResult:
        if inp.travel_to_customer_s is None:
            return EtaResult(None, "unavailable")
        handover = self.handover_s if inp.handover_s is None else inp.handover_s
        if inp.collected_at is not None:
            # no live position: planned travel from the last known point (the store) since collection
            return EtaResult(inp.collected_at + timedelta(seconds=inp.travel_to_customer_s + handover), "estimate")
        if inp.packed:
            pick_remaining = 0.0
        else:
            started = inp.picking_started_at or inp.order_created_at
            pick_remaining = max(0.0, self.pick_s - (inp.now - started).total_seconds())
        if inp.rider_arrival_s is None:
            arrival, label = self.assumed_arrival_s, "estimate"
        else:
            arrival, label = max(0.0, inp.rider_arrival_s), "planned"
        lead = max(pick_remaining, arrival)
        return EtaResult(inp.now + timedelta(seconds=lead + inp.travel_to_customer_s + handover), label)
