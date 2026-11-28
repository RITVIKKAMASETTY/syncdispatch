"""Store choice policies (Step 4). Pure: callers gather the numbers from present information only.

* RoadTimeStoreSelection         - the frozen baseline: lowest planned road time to the customer, then distance,
                                   then store id (exactly domain.flow.rank_stores).
* EarliestCompletionStoreSelection - Step 4: among stores that can reserve the WHOLE cart, the earliest predicted
  completion  = max(bag ready incl. the picker queue, earliest eligible rider arrival) + delivery travel + handover.
  The two waits overlap, so only the larger one counts. Riders expected to become free are included by the caller.
  Without any rider estimate the rank is ready time + delivery travel. Ties: road time, distance, store id.
The chosen store is fixed after reservation (Step 4); the shared capacity rule still decides acceptance.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol

from app.domain.flow import StoreOption, rank_stores


@dataclass(frozen=True)
class StoreCandidate:
    store_id: str
    planned_s: float  # planned road time store -> customer (current condition)
    distance_m: float
    ready_s: float  # seconds from now until the bag is expected to be packed (queue + planning pick estimate)
    rider_arrival_s: float | None  # earliest eligible rider arrival at the store (None = no rider estimate)
    handover_s: float

    def completion_s(self) -> float:
        lead = self.ready_s if self.rider_arrival_s is None else max(self.ready_s, self.rider_arrival_s)
        return lead + self.planned_s + self.handover_s


class StoreSelectionPolicy(Protocol):
    name: str

    def rank(self, options: Iterable[StoreCandidate]) -> list[StoreCandidate]: ...


class RoadTimeStoreSelection:
    name = "road_time"

    def rank(self, options: Iterable[StoreCandidate]) -> list[StoreCandidate]:
        opts = list(options)
        order = rank_stores(StoreOption(o.store_id, o.planned_s, o.distance_m) for o in opts)
        by = {o.store_id: o for o in opts}
        return [by[x.store_id] for x in order]


class EarliestCompletionStoreSelection:
    name = "earliest_completion"

    def rank(self, options: Iterable[StoreCandidate]) -> list[StoreCandidate]:
        return sorted(options, key=lambda o: (round(o.completion_s(), 6), o.planned_s, o.distance_m, o.store_id))
