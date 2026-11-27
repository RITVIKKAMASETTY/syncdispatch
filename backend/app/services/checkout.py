"""Checkout: among stores that have ALL items, the one with the lowest ROAD travel time to the customer.

Routing happens in prepare() BEFORE the stock transaction (no database lock is ever held during a network
call). place_order() then locks inventory in SKU order and rechecks stock store by store in ranked order;
if stock changed meanwhile it simply moves to the next ranked store, so stock can never be oversold.
If no store has usable road data, nothing is reserved and the customer is asked to retry.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Customer, Inventory, Order, OrderItem, Product, Reservation, Store
from app.adapters.routing.service import RoutingUnavailable
from app.domain import events as E
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.preferences import validate_preference
from app.domain.states import OrderStatus
from app.domain.stock import StockLine, shortfalls
from app.ports import GeoPoint
from app.services.common import audit, emit_order, refresh_eta, request_dispatch
from app.services.travel import BaseLegs, ConditionState, current_condition, leg_m, leg_s, provenance

MAX_LINES = 30
MAX_QTY = 20


@dataclass
class CartLine:
    sku: str
    qty: int
    substitute_sku: str | None = None


class StaleRouting(Exception):
    """The travel condition changed between routing and commit: plan again with the new version."""


@dataclass
class RankedStore:
    store_id: str
    planned_s: float
    distance_m: float
    legs: BaseLegs


@dataclass
class CheckoutPrep:
    location_id: str
    dest: GeoPoint
    state: ConditionState
    ranked: list[RankedStore]
    unroutable: list[str]


def prepare(ctx, location_id: str) -> CheckoutPrep:
    """Network step, outside any transaction: one table call per profile, all stores -> customer."""
    with ctx.session_factory() as s:
        state = current_condition(s)
        stores = s.execute(select(Store).order_by(Store.id)).scalars().all()
        if s.get(Customer, location_id) is None:
            raise ValidationFailed("Unknown delivery location.")
    dest = ctx.points.get(location_id)
    if dest is None:
        raise ValidationFailed("This delivery location is not on the road map.")
    origins = [ctx.points.get(st.id) or GeoPoint(st.lat, st.lng) for st in stores]
    table = ctx.planner.base_table(origins, [dest])
    profile = ctx.planner.profile(state)
    now = ctx.clock.now()
    ranked, unroutable = [], []
    for st, row in zip(stores, table):
        legs = row[0]
        cell = legs.for_profile(profile)
        if leg_s(cell) is None:
            unroutable.append(st.id)
            continue
        ranked.append(RankedStore(st.id, ctx.planner.planned(leg_s(cell), state, now), leg_m(cell), legs))
    ranked.sort(key=lambda r: (r.planned_s, r.distance_m, r.store_id))  # time, then distance, then store ID
    if not ranked:
        raise RoutingUnavailable("No travel time is available for any store right now.")
    return CheckoutPrep(location_id, dest, state, ranked, unroutable)


@dataclass
class CheckoutInput:
    location_id: str
    items: list[CartLine]
    missing_item_mode: str
    missing_item_backup: str | None = None
    substitutes: dict[str, str] = field(default_factory=dict)


def place_order(session: Session, ctx, customer_id: str, req: CheckoutInput, prep: CheckoutPrep) -> Order:
    """Must run inside an open transaction. Each store attempt is a savepoint. No network calls here."""
    if prep.location_id != req.location_id:
        raise ValidationFailed("Routing was prepared for a different delivery location.")
    if current_condition(session, lock=True).version != prep.state.version:
        raise StaleRouting("travel condition changed")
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

    shortages: dict[str, dict[str, int]] = {}

    for rs in prep.ranked:
        store = session.get(Store, rs.store_id)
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
        return _create(session, ctx, sp, store, rows, wanted, products, pref, loc, customer_id, rs, prep)

    raise Conflict(
        "No single store has every item in your cart. Remove or reduce the items listed.",
        code="NO_SINGLE_STORE",
        details={"shortages": shortages, "names": {s: products[s].name for s in skus},
                 "stores_without_travel_time": prep.unroutable},
    )


def _create(session, ctx, sp, store, rows, wanted, products, pref, loc, customer_id, rs: RankedStore,
            prep: CheckoutPrep) -> Order:
    now = ctx.clock.now()
    for r in rows:
        r.reserved += wanted[r.sku]
        r.version += 1
    total = sum(products[s].price_paise * q for s, q in wanted.items())
    o = Order(
        customer_id=customer_id, store_id=store.id, status=OrderStatus.CONFIRMED.value, version=1,
        delivery_lat=prep.dest.lat, delivery_lng=prep.dest.lng, delivery_point_id=prep.dest.point_id,
        delivery_label=f"{loc.area} ({loc.name})",
        total_paise=total, missing_item_mode=pref.mode.value,
        missing_item_backup=pref.backup.value if pref.backup else None,
        base_to_customer_dry_s=leg_s(rs.legs.dry), base_to_customer_rain_s=leg_s(rs.legs.rain),
        dist_to_customer_dry_m=leg_m(rs.legs.dry), dist_to_customer_rain_m=leg_m(rs.legs.rain),
        routing_info={"dry": provenance(rs.legs.dry), "rain": provenance(rs.legs.rain),
                      "store_choice": {"planned_s": round(rs.planned_s, 1), "distance_m": round(rs.distance_m, 1),
                                       "condition": prep.state.tag,
                                       "ranked": [r.store_id for r in prep.ranked], "unroutable": prep.unroutable}},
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
    refresh_eta(session, ctx, o, state=prep.state)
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
