"""Read models for the four screens. Every entity carries its version for live merging."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.adapters.db.models import (
    Alert,
    Assignment,
    Customer,
    DeadLetter,
    Inventory,
    Order,
    Outbox,
    PickingTask,
    Product,
    Rider,
    Store,
)
from app.domain import safety_guard
from app.domain.errors import NotFound
from app.domain.states import (
    ACTIVE_ASSIGNMENT_STATUSES,
    CANCELLABLE_ORDER_STATUSES,
    OPEN_ORDER_STATUSES,
    AssignmentStatus,
    OrderStatus,
    can_collect,
)
from app.services.common import ledger_of

ACTIVE = [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]


def _iso(d: datetime | None):
    return d.isoformat() if d else None


# ---------------------------------------------------------------- orders

def timeline(o: Order) -> list[dict]:
    steps = [
        ("CONFIRMED", "Order confirmed", o.created_at),
        ("PICKING", "Store is picking", o.picking_started_at),
        ("PACKED", "Packed and ready", o.packed_at),
        ("RIDER", "Rider assigned", o.rider_assigned_at),
        ("PICKED_UP", "Out for delivery", o.picked_up_at),
        ("DELIVERED", "Delivered", o.delivered_at),
    ]
    out = []
    current_marked = False
    for key, label, at in steps:
        if at is not None:
            state = "done"
        elif o.status == OrderStatus.CANCELLED:
            state = "skipped"
        elif not current_marked:
            state, current_marked = "current", True
        else:
            state = "pending"
        out.append({"key": key, "label": label, "at": _iso(at), "state": state})
    if o.status == OrderStatus.CANCELLED:
        out.append({"key": "CANCELLED", "label": "Cancelled", "at": _iso(o.cancelled_at), "state": "cancelled"})
    return out


def _assignments_for(session: Session, order_ids: list) -> dict:
    if not order_ids:
        return {}
    rows = session.execute(
        select(Assignment, Rider).join(Rider, Rider.id == Assignment.rider_id)
        .where(Assignment.order_id.in_(order_ids)).order_by(Assignment.offered_at)
    ).all()
    out: dict = {}
    for a, r in rows:
        # latest active one wins, else latest of any
        cur = out.get(a.order_id)
        if cur is None or a.status in ACTIVE or cur[0].status not in ACTIVE:
            out[a.order_id] = (a, r)
    return out


SOURCE_TEXT = {"live": "live road routing", "matrix": "saved road matrix", "cache": "cached road route"}


def route_label(o: Order) -> str:
    info = o.eta_info or {}
    if not info.get("source"):
        return "travel time unavailable"
    cond = info.get("condition", "DRY").lower()
    return f"{SOURCE_TEXT.get(info['source'], info['source'])}, {cond} conditions"


def order_out(o: Order, store: Store | None, a_r: tuple | None, products: dict, picking: PickingTask | None,
              now: datetime) -> dict:
    a, r = a_r if a_r else (None, None)
    late = bool(o.first_eta_at and o.status in OPEN_ORDER_STATUSES and now > o.first_eta_at)
    return {
        "id": str(o.id), "version": o.version, "status": o.status, "customer_id": o.customer_id,
        "store_id": o.store_id, "store_name": store.name if store else o.store_id,
        "delivery_label": o.delivery_label, "delivery_lat": o.delivery_lat, "delivery_lng": o.delivery_lng,
        "total_paise": o.total_paise,
        "items": [{"id": str(i.id), "sku": i.sku, "name": i.name, "qty": i.qty, "price_paise": i.price_paise,
                   "substitute_sku": i.substitute_sku,
                   "substitute_name": products.get(i.substitute_sku) if i.substitute_sku else None,
                   "picked": i.picked} for i in o.items],
        "missing_item_mode": o.missing_item_mode, "missing_item_backup": o.missing_item_backup,
        "eta_at": _iso(o.eta_at), "eta_label": o.eta_label, "first_eta_at": _iso(o.first_eta_at),
        "first_eta_label": o.first_eta_label, "route_label": route_label(o),
        "created_at": _iso(o.created_at), "delivered_at": _iso(o.delivered_at), "cancelled_at": _iso(o.cancelled_at),
        "cancel_reason": o.cancel_reason,
        "waiting_since": _iso(o.dispatch_waiting_since), "waiting_reason": o.dispatch_wait_reason,
        "late": late, "picking_status": picking.status if picking else None,
        "assignment": None if a is None else {
            "id": str(a.id), "status": a.status, "version": a.version, "rider_id": r.id, "rider_name": r.name,
            "offered_at": _iso(a.offered_at), "expires_at": _iso(a.expires_at), "accepted_at": _iso(a.accepted_at),
            # Step 4: expected rider arrival at the store (planned) and batch size only - never the other order
            "rider_arrival_at": _iso((a.accepted_at or a.offered_at) + timedelta(seconds=a.plan_to_store_s))
            if a.status in ("OFFERED", "ACCEPTED") else None,
            "trip_orders": len((a.routing_info or {}).get("trip_sequence") or [1]),
        },
        "customer_eta_at": _iso(o.customer_eta_at), "customer_eta_source": (o.customer_eta_info or {}).get("source"),
        # Step 6: two-step checkout hold, stock-out recovery, shipments
        "hold_expires_at": _iso(o.hold_expires_at), "recovery_status": o.recovery_status,
        "substituted": bool(o.substituted), "partial": bool(o.partial),
        "parent_order_id": str(o.parent_order_id) if o.parent_order_id else None,
        "cancellable": o.status in CANCELLABLE_ORDER_STATUSES,
        "timeline": timeline(o),
    }


def orders_out(session: Session, orders: list[Order], now: datetime) -> list[dict]:
    if not orders:
        return []
    ids = [o.id for o in orders]
    stores = {s.id: s for s in session.execute(select(Store)).scalars()}
    asg = _assignments_for(session, ids)
    picks = {t.order_id: t for t in session.execute(select(PickingTask).where(PickingTask.order_id.in_(ids))).scalars()}
    sub_skus = {i.substitute_sku for o in orders for i in o.items if i.substitute_sku}
    products = dict(session.execute(select(Product.sku, Product.name).where(Product.sku.in_(sub_skus))).all()) if sub_skus else {}
    return [order_out(o, stores.get(o.store_id), asg.get(o.id), products, picks.get(o.id), now) for o in orders]


def customer_orders(session: Session, customer_id: str, now: datetime, limit: int = 30) -> list[dict]:
    orders = session.execute(select(Order).where(Order.customer_id == customer_id)
                             .order_by(Order.created_at.desc()).limit(limit)).scalars().all()
    return orders_out(session, list(orders), now)


def order_for_customer(session: Session, customer_id: str, order_id: str, now: datetime) -> dict:
    try:
        oid = uuid.UUID(order_id)
    except ValueError:
        raise NotFound("Order not found.")
    o = session.get(Order, oid)
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    return orders_out(session, [o], now)[0]


# ---------------------------------------------------------------- catalog

def catalog(session: Session, q: str | None, category: str | None, limit: int = 60, offset: int = 0) -> dict:
    avail = (Inventory.on_hand - Inventory.reserved)
    base = (select(Product, func.count().filter(avail > 0).label("stores"), func.max(avail).label("max_avail"))
            .join(Inventory, Inventory.sku == Product.sku).group_by(Product.sku)
            .having(func.max(avail) > 0))
    if q:
        base = base.where(Product.name.ilike(f"%{q.strip()}%"))
    if category:
        base = base.where(Product.category == category)
    total = session.execute(select(func.count()).select_from(base.subquery())).scalar()
    rows = session.execute(base.order_by(Product.category, Product.name).limit(limit).offset(offset)).all()
    cats = session.execute(select(Product.category).distinct().order_by(Product.category)).scalars().all()
    return {
        "items": [{"sku": p.sku, "name": p.name, "category": p.category, "unit": p.unit, "price_paise": p.price_paise,
                   "stores_in_stock": int(n), "max_available": int(m)} for p, n, m in rows],
        "total": int(total or 0), "categories": list(cats),
    }


def locations(session: Session) -> list[dict]:
    return [{"id": c.id, "name": c.name, "area": c.area, "lat": c.lat, "lng": c.lng}
            for c in session.execute(select(Customer).order_by(Customer.id)).scalars()]


# ---------------------------------------------------------------- store

def store_queue(session: Session, store_id: str, now: datetime) -> dict:
    store = session.get(Store, store_id)
    if store is None:
        raise NotFound("Unknown store.")
    recent = now - timedelta(hours=2)
    orders = session.execute(select(Order).where(
        Order.store_id == store_id,
        or_(Order.status.in_(["CONFIRMED", "PICKING", "PACKED"]),
            and_(Order.status == "PICKED_UP", Order.picked_up_at >= recent)),
    ).order_by(Order.created_at)).scalars().all()
    return {"store": {"id": store.id, "name": store.name, "version": store.version},
            "orders": orders_out(session, list(orders), now)}


def store_inventory(session: Session, store_id: str, q: str | None, only_low: bool, limit: int, offset: int) -> dict:
    stmt = select(Inventory, Product).join(Product, Product.sku == Inventory.sku).where(Inventory.store_id == store_id)
    if q:
        stmt = stmt.where(or_(Product.name.ilike(f"%{q.strip()}%"), Product.sku.ilike(f"%{q.strip()}%")))
    if only_low:
        stmt = stmt.where(Inventory.on_hand - Inventory.reserved <= 3)
    total = session.execute(select(func.count()).select_from(stmt.subquery())).scalar()
    rows = session.execute(stmt.order_by(Product.category, Product.name).limit(limit).offset(offset)).all()
    totals = session.execute(select(func.sum(Inventory.on_hand), func.sum(Inventory.reserved))
                             .where(Inventory.store_id == store_id)).one()
    return {
        "items": [{"sku": i.sku, "name": p.name, "category": p.category, "on_hand": i.on_hand, "reserved": i.reserved,
                   "available": i.on_hand - i.reserved, "version": i.version} for i, p in rows],
        "total": int(total or 0), "sum_on_hand": int(totals[0] or 0), "sum_reserved": int(totals[1] or 0),
    }


# ---------------------------------------------------------------- rider

def task_out(session: Session, a: Assignment, o: Order, store: Store) -> dict:
    ok, why = can_collect(o.status, a.status)
    return {
        "assignment_id": str(a.id), "status": a.status, "version": a.version, "order_id": str(o.id),
        "order_status": o.status, "order_version": o.version,
        "store": {"id": store.id, "name": store.name, "lat": store.lat, "lng": store.lng},
        "delivery_label": o.delivery_label, "delivery_lat": o.delivery_lat, "delivery_lng": o.delivery_lng,
        "items": [{"name": i.name, "qty": i.qty} for i in o.items],
        "offered_at": _iso(a.offered_at), "expires_at": _iso(a.expires_at),
        "plan": {"distance_km": round(a.plan_distance_km, 2), "to_store_min": round(a.plan_to_store_s / 60, 1),
                 "to_customer_min": round(a.plan_to_customer_s / 60, 1), "label": a.route_label},
        "can_collect": ok, "collect_blocked_reason": None if ok else why,
        "end_reason": a.end_reason,
        "trip_id": str(a.trip_id) if a.trip_id else None,
        "drop_index": ((a.routing_info or {}).get("trip_sequence") or [str(o.id)]).index(str(o.id)) + 1
        if str(o.id) in ((a.routing_info or {}).get("trip_sequence") or [str(o.id)]) else 1,
        "trip_orders": len((a.routing_info or {}).get("trip_sequence") or [str(o.id)]),
    }


def rider_me(session: Session, ctx, rider_id: str) -> dict:
    r = session.get(Rider, rider_id)
    if r is None:
        raise NotFound("Unknown rider.")
    now = ctx.clock.now()
    led = ledger_of(r)
    lim = ctx.limits
    rows = session.execute(
        select(Assignment, Order, Store).join(Order, Order.id == Assignment.order_id)
        .join(Store, Store.id == Order.store_id).where(Assignment.rider_id == rider_id)
        .order_by(Assignment.offered_at.desc()).limit(8)
    ).all()
    offer = active = None
    offer_batch, active_batch, recent = [], [], []
    trip_of = {}
    for a, o, s in rows:
        t = task_out(session, a, o, s)
        trip_of[t["assignment_id"]] = a.trip_id
        if a.status == AssignmentStatus.OFFERED and offer is None:
            offer = t
        elif a.status == AssignmentStatus.OFFERED and a.trip_id is not None and a.trip_id == trip_of.get(offer["assignment_id"]):
            offer_batch.append(t)  # Step 4: the other drop of the SAME offered trip (own trip only)
        elif a.status in ACTIVE and active is None:
            active = t
        elif a.status in ACTIVE and a.trip_id is not None and active and a.trip_id == trip_of.get(active["assignment_id"]):
            active_batch.append(t)
        else:
            recent.append(t)
    alerts = session.execute(select(Alert).where(Alert.rider_id == rider_id, Alert.resolved_at.is_(None))
                             .order_by(Alert.created_at.desc()).limit(10)).scalars().all()
    from app.services.common import local_today
    fresh_day = led.shift_date != local_today(ctx)
    shift_s = 0.0 if fresh_day and r.status == "OFF_DUTY" else led.current_shift_seconds(now)
    work_s = 0.0 if fresh_day and r.status == "OFF_DUTY" else led.current_work_seconds(now)
    return {
        "rider": {"id": r.id, "name": r.name, "status": r.status, "version": r.version,
                  "idle_since": _iso(r.idle_since), "lat": r.lat, "lng": r.lng,
                  "return_store_id": r.return_store_id, "return_eta_at": _iso(r.return_eta_at),
                  "shift_end_at": _iso(r.shift_end_at)},
        "work": {
            "work_s": work_s, "shift_s": shift_s, "max_work_s": lim.max_continuous_work_s,
            "max_shift_s": lim.max_shift_s, "required_break_s": lim.required_break_s,
            "break_elapsed_s": led.break_elapsed_seconds(now), "break_required": bool(r.break_required),
            "needs_break": work_s >= lim.max_continuous_work_s,
            "shift_exhausted": shift_s >= lim.max_shift_s,
            "note": "Assumed project limits, not verified legal limits.",
        },
        "offer": offer, "active": active, "recent": recent[:5],
        "offer_batch": offer_batch, "active_batch": active_batch,
        "alerts": [{"id": x.id, "kind": x.kind, "severity": x.severity, "message": x.message,
                    "created_at": _iso(x.created_at)} for x in alerts],
    }


# ---------------------------------------------------------------- ops

def ops_overview(session: Session, ctx) -> dict:
    now = ctx.clock.now()
    counts = dict(session.execute(select(Order.status, func.count()).group_by(Order.status)).all())
    active = sum(v for k, v in counts.items() if k in [s.value for s in OPEN_ORDER_STATUSES])
    delivered = session.execute(select(
        func.count(), func.avg(func.extract("epoch", Order.delivered_at - Order.created_at)),
        func.count().filter(Order.delivered_at <= Order.first_eta_at),
        func.count().filter(Order.first_eta_at.is_not(None)),
    ).where(Order.status == "DELIVERED")).one()
    open_orders = session.execute(select(Order).where(
        or_(Order.status.in_([s.value for s in OPEN_ORDER_STATUSES]), Order.updated_at >= now - timedelta(minutes=30))
    ).order_by(Order.created_at.desc()).limit(100)).scalars().all()
    orders = orders_out(session, list(open_orders), now)
    stores = session.execute(select(Store).order_by(Store.id)).scalars().all()
    load = []
    for s in stores:
        c = dict(session.execute(select(Order.status, func.count()).where(
            Order.store_id == s.id, Order.status.in_(["CONFIRMED", "PICKING", "PACKED", "PICKED_UP"])
        ).group_by(Order.status)).all())
        load.append({"store_id": s.id, "name": s.name, "new": c.get("CONFIRMED", 0), "picking": c.get("PICKING", 0),
                     "packed": c.get("PACKED", 0), "out": c.get("PICKED_UP", 0)})
    riders = session.execute(select(Rider).order_by(Rider.id)).scalars().all()
    active_by_rider = {a.rider_id: a for a in session.execute(
        select(Assignment).where(Assignment.status.in_(ACTIVE))).scalars()}
    rider_rows = []
    for r in riders:
        led = ledger_of(r)
        a = active_by_rider.get(r.id)
        rider_rows.append({"id": r.id, "name": r.name, "status": r.status, "version": r.version,
                           "idle_since": _iso(r.idle_since), "work_s": led.current_work_seconds(now),
                           "shift_s": led.current_shift_seconds(now),
                           "needs_break": safety_guard.needs_break(ctx.limits, led, now),
                           "assignment_status": a.status if a else None,
                           "order_id": str(a.order_id) if a else None})
    status_counts = {k: 0 for k in ("OFF_DUTY", "IDLE", "BUSY", "ON_BREAK", "RETURNING")}
    for r in riders:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1
    n, avg_s, on_time, with_eta = delivered
    return {
        "generated_at": now.isoformat(),
        "metrics": {
            "active": active, "delivered": counts.get("DELIVERED", 0), "cancelled": counts.get("CANCELLED", 0),
            "avg_delivery_s": float(avg_s) if avg_s is not None else None,
            "delivered_by_first_eta": int(on_time or 0), "delivered_with_first_eta": int(with_eta or 0),
            "delivered_by_first_eta_pct": (round(100.0 * on_time / with_eta, 1) if with_eta else None),
            "delivered_by_first_eta_note": "Delivered by first ETA: temporary measure, not the final SLA.",
        },
        "orders": orders,
        "waiting": [o for o in orders if o["waiting_since"]],
        "late": [o for o in orders if o["late"]],
        "store_load": load,
        "riders": rider_rows,
        "rider_counts": status_counts,
    }


def ops_map(session: Session) -> dict:
    stores = session.execute(select(Store)).scalars().all()
    riders = session.execute(select(Rider)).scalars().all()
    customers = session.execute(select(Customer)).scalars().all()
    open_orders = session.execute(select(Order).where(Order.status.in_([s.value for s in OPEN_ORDER_STATUSES]))).scalars().all()
    pts = [(s.lat, s.lng) for s in stores] + [(r.lat, r.lng) for r in riders] + [(c.lat, c.lng) for c in customers]
    lats, lngs = [p[0] for p in pts], [p[1] for p in pts]
    return {
        "note": "Schematic positions only. Riders are shown at their saved location; no live movement in Step 1.",
        "bounds": {"min_lat": min(lats), "max_lat": max(lats), "min_lng": min(lngs), "max_lng": max(lngs)} if pts else None,
        "stores": [{"id": s.id, "name": s.name, "lat": s.lat, "lng": s.lng} for s in stores],
        "riders": [{"id": r.id, "name": r.name, "lat": r.lat, "lng": r.lng, "status": r.status} for r in riders],
        "customers": [{"id": c.id, "name": c.name, "lat": c.lat, "lng": c.lng} for c in customers],
        "orders": [{"id": str(o.id), "store_id": o.store_id, "lat": o.delivery_lat, "lng": o.delivery_lng,
                    "status": o.status} for o in open_orders],
    }


def open_alerts(session: Session, limit: int = 30) -> list[dict]:
    rows = session.execute(select(Alert).where(Alert.resolved_at.is_(None)).order_by(Alert.created_at.desc())
                           .limit(limit)).scalars().all()
    return [{"id": a.id, "kind": a.kind, "severity": a.severity, "message": a.message,
             "entity_type": a.entity_type, "entity_id": a.entity_id, "rider_id": a.rider_id,
             "created_at": _iso(a.created_at)} for a in rows]


def counts_for_health(session: Session) -> dict:
    return {
        "outbox_unpublished": session.execute(select(func.count()).select_from(Outbox)
                                              .where(Outbox.published_at.is_(None))).scalar(),
        "dead_letters": session.execute(select(func.count()).select_from(DeadLetter)).scalar(),
    }


def explanation(session: Session, order_id) -> dict | None:
    """Step 4: the latest bounded decision explanation for one order (operations only)."""
    from app.adapters.db.models import DecisionExplanation
    row = session.execute(select(DecisionExplanation).where(DecisionExplanation.order_id == order_id)
                          .order_by(DecisionExplanation.id.desc()).limit(1)).scalars().first()
    return None if row is None else {"order_id": str(order_id), "created_at": _iso(row.created_at),
                                     "assignment_id": str(row.assignment_id) if row.assignment_id else None,
                                     "explanation": row.explanation}
