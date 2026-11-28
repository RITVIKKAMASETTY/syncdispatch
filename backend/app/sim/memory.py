"""In-memory implementations of the storage contracts (domain/ledgers.py) for the simulator.

Same business rules as the PostgreSQL versions (proved by tests/contracts): all-or-nothing reservation,
never oversold, consume/release accounting, one active assignment per rider and per order, idempotent
event processing. Single-threaded simulator: each call is atomic.
"""
from __future__ import annotations

from app.domain.ledgers import DoubleBooking, StockError
from app.domain.stock import StockLine, shortfalls


class MemoryStockLedger:
    def __init__(self, initial: dict[str, dict[str, int]] | None = None):
        self._stock: dict[tuple[str, str], list[int]] = {}  # (store, sku) -> [on_hand, reserved]
        self._res: dict[str, tuple[str, dict[str, int]]] = {}  # order -> (store, lines) ACTIVE only
        self.consumed_units = 0
        self.restocked_units = 0
        for store, lines in (initial or {}).items():
            for sku, q in lines.items():
                self._stock[(store, sku)] = [int(q), 0]

    def line(self, store_id: str, sku: str) -> StockLine:
        oh, rv = self._stock.get((store_id, sku), [0, 0])
        return StockLine(sku, oh, rv)

    def shortfalls(self, store_id: str, lines: dict[str, int]) -> dict[str, int]:
        return shortfalls({s: self.line(store_id, s) for s in lines}, lines)

    def try_reserve(self, store_id: str, order_id, lines: dict[str, int]) -> dict[str, int]:
        oid = str(order_id)
        if oid in self._res:
            raise StockError(f"order {oid} already holds a reservation")
        short = self.shortfalls(store_id, lines)
        if short:
            return short
        for sku in sorted(lines):
            self._stock.setdefault((store_id, sku), [0, 0])[1] += lines[sku]
        self._res[oid] = (store_id, dict(lines))
        return {}

    def _finish(self, order_id, consume: bool) -> dict[str, int]:
        oid = str(order_id)
        if oid not in self._res:
            return {}
        store, lines = self._res.pop(oid)
        for sku in sorted(lines):
            row = self._stock[(store, sku)]
            q = lines[sku]
            if row[1] < q or (consume and row[0] < q):
                raise StockError(f"inventory {store}/{sku} cannot cover reservation of {q}")
            row[1] -= q
            if consume:
                row[0] -= q
                self.consumed_units += q
        return dict(lines)

    def release(self, order_id) -> dict[str, int]:
        return self._finish(order_id, consume=False)

    def consume(self, order_id) -> dict[str, int]:
        return self._finish(order_id, consume=True)

    def restock(self, store_id: str, sku: str, qty: int) -> None:
        if qty < 0:
            raise StockError("restock quantity must be >= 0")
        self._stock.setdefault((store_id, sku), [0, 0])[0] += qty
        self.restocked_units += qty

    def totals(self) -> dict[str, int]:
        return {"on_hand": sum(v[0] for v in self._stock.values()), "reserved": sum(v[1] for v in self._stock.values())}

    def snapshot(self) -> dict[str, dict[str, list[int]]]:
        out: dict[str, dict[str, list[int]]] = {}
        for (s, sku), v in sorted(self._stock.items()):
            out.setdefault(s, {})[sku] = list(v)
        return out


class MemoryAssignmentBook:
    """One active TRIP per rider and one active assignment per order. A trip (Step 4) holds at most
    `max_per_trip` assignments; without a trip id every assignment is its own one-order trip (Steps 1-3)."""

    def __init__(self, max_per_trip: int = 2):
        self.max_per_trip = max_per_trip
        self._trip_of_rider: dict[str, str] = {}
        self._rider_assignments: dict[str, list[str]] = {}
        self._by_order: dict[str, str] = {}
        self._rows: dict[str, tuple[str, str]] = {}

    def open(self, assignment_id: str, order_id, rider_id: str, trip_id: str | None = None) -> None:
        oid = str(order_id)
        trip = trip_id or assignment_id
        cur = self._trip_of_rider.get(rider_id)
        if oid in self._by_order or (cur is not None and cur != trip):
            raise DoubleBooking(f"rider {rider_id} or order {oid} already has an active assignment")
        if len(self._rider_assignments.get(rider_id, [])) >= self.max_per_trip:
            raise DoubleBooking(f"trip {trip} already holds {self.max_per_trip} orders")
        self._trip_of_rider[rider_id] = trip
        self._rider_assignments.setdefault(rider_id, []).append(assignment_id)
        self._by_order[oid] = assignment_id
        self._rows[assignment_id] = (oid, rider_id)

    def close(self, assignment_id: str) -> None:
        row = self._rows.pop(assignment_id, None)
        if row:
            self._by_order.pop(row[0], None)
            lst = self._rider_assignments.get(row[1], [])
            if assignment_id in lst:
                lst.remove(assignment_id)
            if not lst:
                self._rider_assignments.pop(row[1], None)
                self._trip_of_rider.pop(row[1], None)

    def active_for_rider(self, rider_id: str) -> str | None:
        lst = self._rider_assignments.get(rider_id)
        return lst[0] if lst else None

    def active_trip_for_rider(self, rider_id: str) -> str | None:
        return self._trip_of_rider.get(rider_id)

    def active_for_order(self, order_id) -> str | None:
        return self._by_order.get(str(order_id))


class MemoryProcessedLog:
    def __init__(self):
        self._seen: set[tuple[str, str]] = set()

    def first_time(self, group: str, event_id: str) -> bool:
        k = (group, str(event_id))
        if k in self._seen:
            return False
        self._seen.add(k)
        return True
