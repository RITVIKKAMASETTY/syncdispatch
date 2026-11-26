"""Checkout: nearest store (straight line) that has ALL items; reserve atomically."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Customer, Inventory, Order, OrderItem, Product, Reservation, Store
from app.adapters.routing.router import RoutingUnavailable
from app.domain import events as E
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.geo import haversine_km
from app.domain.preferences import validate_preference
from app.domain.states import OrderStatus
from app.domain.stock import StockLine, shortfalls
from app.ports import GeoPoint
from app.services.common import audit, emit_order, raise_alert, refresh_eta, request_dispatch

MAX_LINES = 30
MAX_QTY = 20


@dataclass
class CartLine:
    sku: str
    qty: int
    substitute_sku: str | None = None


@dataclass
class CheckoutInput:
    location_id: str
    items: list[CartLine]
    missing_item_mode: str
    missing_item_backup: str | None = None
    substitutes: dict[str, str] = field(default_factory=dict)


def place_order(session: Session, ctx, customer_id: str, req: CheckoutInput) -> Order:
    """Must run inside an open transaction. Each store attempt is a savepoint."""
    if session.get(Customer, customer_id) is None:
        raise NotFound("Unknown customer.")
    loc = session.get(Customer, req.location_id)
    if loc is None:
        raise ValidationFailed("Unknown delivery location.")
    if not req.items:
        raise ValidationFailed("The cart is empty.")
    if len(req.items) > MAX_LINES:
        raise ValidationFailed(f"At most {MAX_LINES} different products per order.")
    wanted: dict[str, int] = {}
    for line in req.items:
        if line.qty < 1 or line.qty > MAX_QTY:
            raise ValidationFailed(f"Quantity must be between 1 and {MAX_QTY}.", details={"sku": line.sku})
        if line.sku in wanted:
            raise ValidationFailed("Each product may appear once in the cart.", details={"sku": line.sku})
        wanted[line.sku] = line.qty
    subs = dict(req.substitutes or {})
    for line in req.items:
        if line.substitute_sku:
            subs[line.sku] = line.substitute_sku
    skus = sorted(wanted)
    pref = validate_preference(req.missing_item_mode, req.missing_item_backup, subs, skus)

    products = {p.sku: p for p in session.execute(
        select(Product).where(Product.sku.in_(skus + list(pref.substitutes.values())))
    ).scalars()}
    unknown = [s for s in skus + list(pref.substitutes.values()) if s not in products]
    if unknown:
        raise ValidationFailed("Unknown product.", details={"skus": unknown})

    point = GeoPoint(loc.lat, loc.lng)
    stores = sorted(session.execute(select(Store)).scalars(), key=lambda s: (haversine_km(GeoPoint(s.lat, s.lng), point), s.id))
    shortages: dict[str, dict[str, int]] = {}

    for store in stores:
        # route before taking any row locks (routing may be slow)
        try:
            route = ctx.router.route(GeoPoint(store.lat, store.lng), point)
        except RoutingUnavailable:
            route = None
        sp = session.begin_nested()
        rows = session.execute(
            select(Inventory).where(Inventory.store_id == store.id, Inventory.sku.in_(skus))
            .order_by(Inventory.sku).with_for_update()
        ).scalars().all()
        stock = {r.sku: StockLine(r.sku, r.on_hand, r.reserved) for r in rows}
        short = shortfalls(stock, wanted)
        if short:
            sp.rollback()
            shortages[store.id] = short
            continue
        return _create(session, ctx, sp, store, rows, wanted, products, pref, loc, customer_id, route)

    raise Conflict(
        "No single store has every item in your cart. Remove or reduce the items listed.",
        code="NO_SINGLE_STORE",
        details={"shortages": shortages, "names": {s: products[s].name for s in skus}},
    )


def _create(session, ctx, sp, store, rows, wanted, products, pref, loc, customer_id, route) -> Order:
    now = ctx.clock.now()
    for r in rows:
        r.reserved += wanted[r.sku]
        r.version += 1
    total = sum(products[s].price_paise * q for s, q in wanted.items())
    o = Order(
        customer_id=customer_id, store_id=store.id, status=OrderStatus.CONFIRMED.value, version=1,
        delivery_lat=loc.lat, delivery_lng=loc.lng, delivery_label=f"{loc.area} ({loc.name})",
        total_paise=total, missing_item_mode=pref.mode.value,
        missing_item_backup=pref.backup.value if pref.backup else None,
        route_to_customer_s=route.duration_s if route else None,
        route_to_customer_km=route.distance_km if route else None,
        created_at=now, updated_at=now, trace_id=ctx.trace_id,
    )
    session.add(o)
    session.flush()
    for sku in sorted(wanted):
        p = products[sku]
        session.add(OrderItem(order_id=o.id, sku=sku, name=p.name, qty=wanted[sku], price_paise=p.price_paise,
                              substitute_sku=pref.substitutes.get(sku)))
        session.add(Reservation(order_id=o.id, store_id=store.id, sku=sku, qty=wanted[sku], status="ACTIVE",
                                created_at=now, updated_at=now))
    session.flush()
    refresh_eta(session, ctx, o)
    if route is None:
        raise_alert(session, ctx, "routing_unavailable", f"ETA unavailable for order {str(o.id)[:8]}: routing down and no cached route.",
                    entity_type="order", entity_id=o.id, dedupe_key=f"routing_unavailable:checkout:{o.id}")
    emit_order(session, ctx, o, "OrderConfirmed", {"total_paise": total})
    emit(session, ctx, E.INVENTORY, "StockReserved", entity_type="store_inventory", entity_id=store.id,
         version=max(r.version for r in rows), payload={"lines": wanted, "order_id": str(o.id)},
         order_id=o.id, store_id=store.id)
    emit(session, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=o.id, version=o.version,
         payload={}, order_id=o.id, store_id=store.id, customer_id=customer_id)
    request_dispatch(session, ctx, o, "order_confirmed")
    audit(session, ctx, f"customer:{customer_id}", "order.place", "order", o.id, {"store_id": store.id})
    sp.commit()
    return o
