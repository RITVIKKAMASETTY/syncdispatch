"""Step 3 required test 6: memory and PostgreSQL storage follow the SAME business contracts."""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text

from app.adapters.db.ledgers import SqlAssignmentBook, SqlProcessedLog, SqlStockLedger
from app.adapters.db.models import Inventory, Order
from app.domain.ledgers import DoubleBooking, StockError
from app.sim.memory import MemoryAssignmentBook, MemoryProcessedLog, MemoryStockLedger


class SqlHarness:
    """Each operation in its own transaction, like the live services."""

    def __init__(self, sf, clock):
        self.sf, self.clock = sf, clock
        self.orders: dict[str, uuid.UUID] = {}

    @contextmanager
    def tx(self):
        with self.sf() as s, s.begin():
            yield s

    def setup_stock(self, lines: dict[tuple, int]):
        with self.tx() as s:
            s.execute(text("DELETE FROM reservations"))
            for (store, sku), q in lines.items():
                row = s.get(Inventory, (store, sku))
                row.on_hand, row.reserved = q, 0

    def oid(self, name: str) -> uuid.UUID:
        if name not in self.orders:
            with self.tx() as s:
                now = self.clock.now()
                o = Order(customer_id="C01", store_id="S1", status="CONFIRMED", delivery_lat=0, delivery_lng=0,
                          delivery_label="t", total_paise=0, missing_item_mode="SEND_REST", created_at=now, updated_at=now,
                          trace_id="contract")
                s.add(o)
                s.flush()
                self.orders[name] = o.id
        return self.orders[name]

    def stock(self, fn):
        with self.tx() as s:
            return fn(SqlStockLedger(s, self.clock))

    def book(self, fn):
        with self.tx() as s:
            return fn(SqlAssignmentBook(s, self.clock))

    def log(self, fn):
        with self.tx() as s:
            return fn(SqlProcessedLog(s, self.clock))


class MemHarness:
    def __init__(self):
        self.ledger, self._book, self._log = None, MemoryAssignmentBook(), MemoryProcessedLog()

    def setup_stock(self, lines):
        init: dict = {}
        for (store, sku), q in lines.items():
            init.setdefault(store, {})[sku] = q
        self.ledger = MemoryStockLedger(init)

    def oid(self, name):
        return name

    def stock(self, fn):
        return fn(self.ledger)

    def book(self, fn):
        return fn(self._book)

    def log(self, fn):
        return fn(self._log)


@pytest.fixture(params=["memory", "postgresql"])
def h(request, sf, clock):
    if request.param == "memory":
        return MemHarness()
    return SqlHarness(sf, clock)


def _skus(sf):
    with sf() as s:
        return s.execute(text("SELECT sku FROM inventory WHERE store_id='S1' ORDER BY sku LIMIT 2")).scalars().all()


def test_reservation_is_all_or_nothing_and_never_oversold(h, sf):
    a, b = _skus(sf)
    h.setup_stock({("S1", a): 5, ("S1", b): 0})
    short = h.stock(lambda L: L.try_reserve("S1", h.oid("o1"), {a: 2, b: 1}))
    assert short == {b: 1}
    assert h.stock(lambda L: L.line("S1", a)).available == 5  # nothing reserved
    assert h.stock(lambda L: L.try_reserve("S1", h.oid("o2"), {a: 5})) == {}
    assert h.stock(lambda L: L.line("S1", a)).available == 0
    assert h.stock(lambda L: L.try_reserve("S1", h.oid("o3"), {a: 1})) == {a: 1}  # last unit already taken
    assert h.stock(lambda L: L.shortfalls("S1", {a: 1})) == {a: 1}


def test_consume_release_and_restock_accounting(h, sf):
    a, _ = _skus(sf)
    h.setup_stock({("S1", a): 10})
    assert h.stock(lambda L: L.try_reserve("S1", h.oid("o1"), {a: 3})) == {}
    assert h.stock(lambda L: L.try_reserve("S1", h.oid("o2"), {a: 4})) == {}
    assert h.stock(lambda L: L.consume(h.oid("o1"))) == {a: 3}  # on_hand and reserved go down together
    line = h.stock(lambda L: L.line("S1", a))
    assert (line.on_hand, line.reserved, line.available) == (7, 4, 3)
    assert h.stock(lambda L: L.release(h.oid("o2"))) == {a: 4}  # release returns reserved units
    line = h.stock(lambda L: L.line("S1", a))
    assert (line.on_hand, line.reserved) == (7, 0)
    assert h.stock(lambda L: L.consume(h.oid("o2"))) == {}  # nothing left to consume: no double sale
    h.stock(lambda L: L.restock("S1", a, 5))
    assert h.stock(lambda L: L.line("S1", a)).on_hand == 12
    with pytest.raises(StockError):
        h.stock(lambda L: L.restock("S1", a, -1))


def test_one_active_assignment_per_rider_and_per_order(h):
    o1, o2 = h.oid("o1"), h.oid("o2")
    a1, a2, a3, a4 = (str(uuid.uuid4()) for _ in range(4))
    h.book(lambda B: B.open(a1, o1, "R01"))
    with pytest.raises(DoubleBooking):
        h.book(lambda B: B.open(a2, o2, "R01"))  # same rider
    with pytest.raises(DoubleBooking):
        h.book(lambda B: B.open(a3, o1, "R02"))  # same order
    assert h.book(lambda B: B.active_for_rider("R01")) == a1
    assert h.book(lambda B: B.active_for_order(o1)) == a1
    h.book(lambda B: B.close(a1))
    h.book(lambda B: B.open(a4, o1, "R01"))  # free again after closing
    assert h.book(lambda B: B.active_for_order(o1)) == a4


def test_event_processed_once_per_group(h):
    eid = str(uuid.uuid4())
    assert h.log(lambda L: L.first_time("g1", eid)) is True
    assert h.log(lambda L: L.first_time("g1", eid)) is False
    assert h.log(lambda L: L.first_time("g2", eid)) is True
