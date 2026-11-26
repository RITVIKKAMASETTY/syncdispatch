"""Store actions: picking tasks, ticking items, packing."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Order, OrderItem, PickingTask
from app.domain.errors import NotFound, ValidationFailed
from app.domain.states import OrderStatus, PickingStatus, order_transition, picking_transition
from app.services.common import Deferred, active_assignment, audit, bump, emit_order, refresh_eta


def _order_for_store(session: Session, store_id: str, order_id) -> Order:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.store_id != store_id:
        raise NotFound("Order not found for this store.")
    return o


def _task(session: Session, order_id) -> PickingTask | None:
    return session.execute(
        select(PickingTask).where(PickingTask.order_id == order_id).with_for_update()
    ).scalars().first()


def ensure_picking_task(session: Session, ctx, order_id) -> str:
    """Consumer of picking.tasks. Business-level dedupe: one task per order."""
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None:
        raise Deferred(f"order {order_id} not visible yet")
    if _task(session, o.id) is not None:
        return "exists"
    if o.status != OrderStatus.CONFIRMED:
        return "skipped_not_confirmed"
    t = PickingTask(order_id=o.id, store_id=o.store_id, status=PickingStatus.NEW.value, created_at=ctx.clock.now())
    session.add(t)
    session.flush()
    bump(o, ctx)
    emit_order(session, ctx, o, "PickingTaskCreated", {"picking_status": t.status})
    return "created"


def start_picking(session: Session, ctx, store_id: str, order_id) -> Order:
    o = _order_for_store(session, store_id, order_id)
    t = _task(session, o.id)
    if t is None:  # worker has not created it yet (e.g. Redis was down): same business key
        if o.status != OrderStatus.CONFIRMED:
            order_transition(o.status, OrderStatus.PICKING)
        t = PickingTask(order_id=o.id, store_id=o.store_id, status=PickingStatus.NEW.value, created_at=ctx.clock.now())
        session.add(t)
        session.flush()
    picking_transition(t.status, PickingStatus.PICKING)
    order_transition(o.status, OrderStatus.PICKING)
    now = ctx.clock.now()
    t.status, t.started_at, t.version = PickingStatus.PICKING.value, now, t.version + 1
    o.status, o.picking_started_at = OrderStatus.PICKING.value, now
    bump(o, ctx)
    refresh_eta(session, ctx, o, active_assignment(session, o.id))
    emit_order(session, ctx, o, "OrderStatusChanged", {"picking_status": t.status})
    audit(session, ctx, f"store:{store_id}", "picking.start", "order", o.id)
    return o


def set_item_picked(session: Session, ctx, store_id: str, order_id, item_id, picked: bool) -> Order:
    o = _order_for_store(session, store_id, order_id)
    if o.status != OrderStatus.PICKING:
        raise ValidationFailed("Start picking before ticking items.", code="NOT_PICKING")
    item = session.get(OrderItem, uuid.UUID(str(item_id)), with_for_update=True)
    if item is None or item.order_id != o.id:
        raise NotFound("Item not found on this order.")
    if item.picked != picked:
        item.picked = picked
        item.version += 1
        bump(o, ctx)
        emit_order(session, ctx, o, "OrderItemPicked", {"item_id": str(item.id), "picked": picked})
    return o


def mark_packed(session: Session, ctx, store_id: str, order_id) -> Order:
    o = _order_for_store(session, store_id, order_id)
    order_transition(o.status, OrderStatus.PACKED)
    missing = [i.name for i in o.items if not i.picked]
    if missing:
        raise ValidationFailed("Tick every item before packing.", code="ITEMS_NOT_TICKED", details={"items": missing})
    t = _task(session, o.id)
    picking_transition(t.status, PickingStatus.PACKED)
    now = ctx.clock.now()
    t.status, t.packed_at, t.version = PickingStatus.PACKED.value, now, t.version + 1
    o.status, o.packed_at = OrderStatus.PACKED.value, now
    bump(o, ctx)
    refresh_eta(session, ctx, o, active_assignment(session, o.id))
    emit_order(session, ctx, o, "OrderStatusChanged", {"picking_status": t.status})
    audit(session, ctx, f"store:{store_id}", "picking.packed", "order", o.id)
    return o
