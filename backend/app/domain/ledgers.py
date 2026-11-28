"""Storage contracts shared by the live system (PostgreSQL) and the simulator (memory).

Both implementations must pass the same contract tests (tests/contracts/):
* StockLedger      - available = on_hand - reserved; try_reserve is ALL-OR-NOTHING; nothing is ever oversold;
                     release returns reserved units; consume removes them from on_hand and reserved together.
* AssignmentBook   - at most ONE active assignment per rider and per order (DoubleBooking otherwise).
* ProcessedLog     - an event id is processed once per consumer group.
"""
from __future__ import annotations

from typing import Protocol

from app.domain.stock import StockLine


class DoubleBooking(Exception):
    pass


class StockError(Exception):
    pass


class StockLedger(Protocol):
    def line(self, store_id: str, sku: str) -> StockLine: ...

    def shortfalls(self, store_id: str, lines: dict[str, int]) -> dict[str, int]:
        """Read-only: {sku: missing} for this store; empty = it can fill every line."""
        ...

    def try_reserve(self, store_id: str, order_id: str, lines: dict[str, int]) -> dict[str, int]:
        """Reserve every line or nothing. Returns {} on success, else the shortfalls (nothing reserved)."""
        ...

    def release(self, order_id: str) -> dict[str, int]: ...

    def consume(self, order_id: str) -> dict[str, int]: ...

    def restock(self, store_id: str, sku: str, qty: int) -> None: ...


class AssignmentBook(Protocol):
    def open(self, assignment_id: str, order_id: str, rider_id: str, trip_id: str | None = None) -> None:
        """Raises DoubleBooking if the order already has an active assignment, or the rider has an active
        assignment of ANOTHER trip, or the trip is full (Step 4: at most 2 orders per trip). Without a trip id
        every assignment is its own trip (one active assignment per rider, as in Steps 1-3)."""
        ...

    def close(self, assignment_id: str) -> None: ...

    def active_for_rider(self, rider_id: str) -> str | None: ...

    def active_for_order(self, order_id: str) -> str | None: ...


class ProcessedLog(Protocol):
    def first_time(self, group: str, event_id: str) -> bool: ...
