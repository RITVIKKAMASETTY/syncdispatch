"""PostgreSQL implementations of the storage contracts (domain/ledgers.py), used by the live services.

They work inside the caller's transaction (the caller owns commit/rollback). Inventory rows are locked
in SKU order before checking stock, so concurrent checkouts can never oversell.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Inventory, ProcessedEvent, Reservation
from app.domain.ledgers import DoubleBooking, StockError
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, AssignmentStatus
from app.domain.stock import StockLine, shortfalls

ACTIVE = [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]


def _oid(order_id) -> uuid.UUID:
    return order_id if isinstance(order_id, uuid.UUID) else uuid.UUID(str(order_id))


class SqlStockLedger:
    def __init__(self, session: Session, clock):
        self.s, self.clock = session, clock

    def _rows(self, store_id: str, skus, lock: bool) -> dict[str, Inventory]:
        q = select(Inventory).where(Inventory.store_id == store_id, Inventory.sku.in_(sorted(skus))).order_by(Inventory.sku)
        if lock:
            q = q.with_for_update()
        return {r.sku: r for r in self.s.execute(q).scalars()}

    def line(self, store_id: str, sku: str) -> StockLine:
        r = self.s.get(Inventory, (store_id, sku))
        return StockLine(sku, r.on_hand, r.reserved) if r else StockLine(sku, 0, 0)

    def shortfalls(self, store_id: str, lines: dict[str, int]) -> dict[str, int]:
        rows = self._rows(store_id, lines, lock=False)
        return shortfalls({k: StockLine(k, r.on_hand, r.reserved) for k, r in rows.items()}, lines)

    def try_reserve(self, store_id: str, order_id, lines: dict[str, int]) -> dict[str, int]:
        rows = self._rows(store_id, lines, lock=True)  # locks taken in SKU order
        short = shortfalls({k: StockLine(k, r.on_hand, r.reserved) for k, r in rows.items()}, lines)
        if short:
            return short  # nothing reserved
        now = self.clock.now()
        for sku in sorted(lines):
            r = rows[sku]
            r.reserved += lines[sku]
            r.version += 1
            self.s.add(Reservation(order_id=_oid(order_id), store_id=store_id, sku=sku, qty=lines[sku], status="ACTIVE",
                                   created_at=now, updated_at=now))
        self.s.flush()
        return {}

    def _finish(self, order_id, status: str, consume: bool) -> dict[str, int]:
        res = self.s.execute(select(Reservation).where(Reservation.order_id == _oid(order_id), Reservation.status == "ACTIVE")
                             .order_by(Reservation.sku).with_for_update()).scalars().all()
        now = self.clock.now()
        out = {}
        for rs in res:
            inv = self.s.get(Inventory, (rs.store_id, rs.sku), with_for_update=True)
            if inv.reserved < rs.qty or (consume and inv.on_hand < rs.qty):
                raise StockError(f"inventory {rs.store_id}/{rs.sku} cannot cover reservation of {rs.qty}")
            inv.reserved -= rs.qty
            if consume:
                inv.on_hand -= rs.qty
            inv.version += 1
            rs.status, rs.updated_at, rs.version = status, now, rs.version + 1
            out[rs.sku] = rs.qty
        self.s.flush()
        return out

    def release(self, order_id) -> dict[str, int]:
        return self._finish(order_id, "RELEASED", consume=False)

    def consume(self, order_id) -> dict[str, int]:
        return self._finish(order_id, "CONSUMED", consume=True)

    def restock(self, store_id: str, sku: str, qty: int) -> None:
        if qty < 0:
            raise StockError("restock quantity must be >= 0")
        r = self.s.get(Inventory, (store_id, sku), with_for_update=True)
        if r is None:
            self.s.add(Inventory(store_id=store_id, sku=sku, on_hand=qty, reserved=0, version=1))
        else:
            r.on_hand += qty
            r.version += 1
        self.s.flush()


class SqlAssignmentBook:
    """Uniqueness is enforced by the partial unique indexes on assignments (rider and order)."""

    def __init__(self, session: Session, clock=None):
        self.s, self.clock = session, clock

    def open_row(self, a: Assignment) -> Assignment:
        try:
            with self.s.begin_nested():
                self.s.add(a)
                self.s.flush()
        except IntegrityError as e:
            raise DoubleBooking(str(e.orig).splitlines()[0]) from e
        return a

    def open(self, assignment_id: str, order_id, rider_id: str) -> None:
        now = self.clock.now()
        self.open_row(Assignment(
            id=uuid.UUID(str(assignment_id)), order_id=_oid(order_id), rider_id=rider_id,
            status=AssignmentStatus.OFFERED.value, policy="contract", plan_distance_km=0, plan_to_store_s=0,
            plan_wait_s=0, plan_to_customer_s=0, plan_handover_s=0, plan_cautious_s=0, route_label="contract",
            offered_at=now, expires_at=now + timedelta(minutes=2)))

    def close(self, assignment_id: str) -> None:
        a = self.s.get(Assignment, uuid.UUID(str(assignment_id)), with_for_update=True)
        if a is not None and a.status in ACTIVE:
            a.status, a.version = AssignmentStatus.CANCELLED.value, a.version + 1
            self.s.flush()

    def active_for_rider(self, rider_id: str) -> str | None:
        a = self.s.execute(select(Assignment.id).where(Assignment.rider_id == rider_id,
                                                       Assignment.status.in_(ACTIVE))).scalar()
        return str(a) if a else None

    def active_for_order(self, order_id) -> str | None:
        a = self.s.execute(select(Assignment.id).where(Assignment.order_id == _oid(order_id),
                                                       Assignment.status.in_(ACTIVE))).scalar()
        return str(a) if a else None


class SqlProcessedLog:
    def __init__(self, session: Session, clock):
        self.s, self.clock = session, clock

    def first_time(self, group: str, event_id: str) -> bool:
        return self.s.execute(insert(ProcessedEvent).values(
            consumer_group=group, event_id=uuid.UUID(str(event_id)), processed_at=self.clock.now()
        ).on_conflict_do_nothing().returning(ProcessedEvent.event_id)).scalar() is not None
