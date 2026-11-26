"""Cancellation before pickup: release stock, cancel picking and any assignment, free the rider."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Assignment, Inventory, Order, PickingTask, Reservation, Rider
from app.domain import events as E
from app.domain.errors import Conflict, NotFound
from app.domain.states import (
    CANCELLABLE_ORDER_STATUSES,
    AssignmentStatus,
    OrderStatus,
    PickingStatus,
    RiderStatus,
)
from app.services.common import (
    active_assignment,
    audit,
    bump,
    emit_order,
    request_dispatch_for_waiting,
    set_rider_status,
)


def cancel_order(session: Session, ctx, order_id, *, actor: str, reason: str,
                 customer_id: str | None = None) -> Order:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or (customer_id is not None and o.customer_id != customer_id):
        raise NotFound("Order not found.")
    if o.status not in CANCELLABLE_ORDER_STATUSES:
        raise Conflict(f"An order that is {o.status.replace('_', ' ').lower()} cannot be cancelled.",
                       code="NOT_CANCELLABLE")
    now = ctx.clock.now()
    freed_rider = False
    a: Assignment | None = active_assignment(session, o.id, lock=True)
    if a is not None:
        if a.status == AssignmentStatus.COLLECTED:  # defensive: cannot happen with order not PICKED_UP
            raise Conflict("Collected orders cannot be cancelled.", code="NOT_CANCELLABLE")
        a.status, a.version, a.ended_at, a.end_reason = AssignmentStatus.CANCELLED.value, a.version + 1, now, "order_cancelled"
        r = session.get(Rider, a.rider_id, with_for_update=True)
        if r.status == RiderStatus.BUSY:
            set_rider_status(session, ctx, r, RiderStatus.IDLE, reason="order_cancelled")
            if r.idle_since is None:
                r.idle_since = now
            freed_rider = True
        emit(session, ctx, E.ASSIGNMENTS, "AssignmentCancelled", entity_type="assignment", entity_id=a.id,
             version=a.version, payload={"status": a.status, "reason": "order_cancelled"},
             order_id=o.id, rider_id=a.rider_id, store_id=o.store_id, customer_id=o.customer_id)

    t = session.execute(select(PickingTask).where(PickingTask.order_id == o.id).with_for_update()).scalars().first()
    if t is not None and t.status != PickingStatus.CANCELLED:
        t.status, t.version = PickingStatus.CANCELLED.value, t.version + 1

    lines = {}
    for rs in session.execute(
        select(Reservation).where(Reservation.order_id == o.id, Reservation.status == "ACTIVE")
        .order_by(Reservation.sku).with_for_update()
    ).scalars():
        inv = session.get(Inventory, (rs.store_id, rs.sku), with_for_update=True)
        inv.reserved -= rs.qty
        inv.version += 1
        rs.status, rs.updated_at, rs.version = "RELEASED", now, rs.version + 1
        lines[rs.sku] = rs.qty

    o.status, o.cancelled_at, o.cancel_reason = OrderStatus.CANCELLED.value, now, reason
    o.dispatch_waiting_since, o.dispatch_wait_reason = None, None
    o.eta_at, o.eta_label = None, "cancelled"
    bump(o, ctx)
    emit_order(session, ctx, o, "OrderStatusChanged", {"cancel_reason": reason})
    if lines:
        emit(session, ctx, E.INVENTORY, "StockReleased", entity_type="store_inventory", entity_id=o.store_id,
             version=o.version, payload={"lines": lines, "order_id": str(o.id)}, order_id=o.id, store_id=o.store_id)
    if freed_rider:
        request_dispatch_for_waiting(session, ctx, "rider_free")
    audit(session, ctx, actor, "order.cancel", "order", o.id, {"reason": reason})
    return o
