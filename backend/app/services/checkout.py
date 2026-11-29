"""Checkout: among stores that have ALL items, the one with the lowest ROAD travel time to the customer.

Routing happens in prepare() BEFORE the stock transaction (no database lock is ever held during a network
call). place_order() then locks inventory in SKU order and rechecks stock store by store in ranked order;
if stock changed meanwhile it simply moves to the next ranked store, so stock can never be oversold.
If no store has usable road data, nothing is reserved and the customer is asked to retry.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.ledgers import SqlStockLedger
from app.adapters.db.models import Customer, Inventory, Order, OrderItem, Product, Store
from app.adapters.routing.service import RoutingUnavailable
from app.domain import events as E
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.preferences import validate_preference
from app.domain.states import OrderStatus
from app.domain.flow import StoreOption, rank_stores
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
    from app.services.closures_live import allowed
    for st, origin, row in zip(stores, origins, table):
        legs = row[0]
        cell = legs.for_profile(profile)
        if leg_s(cell) is None:
            unroutable.append(st.id)
            continue
        if ctx.settings.ruleset == "v2" and not allowed(ctx, origin, dest, leg_m(cell)):
            unroutable.append(st.id)  # Step 6: cannot be proved to avoid a closed road -> not used
            continue
        ranked.append(RankedStore(st.id, ctx.planner.planned(leg_s(cell), state, now), leg_m(cell), legs))
    order = rank_stores(StoreOption(r.store_id, r.planned_s, r.distance_m) for r in ranked)  # shared rule
    by_id = {r.store_id: r for r in ranked}
    ranked = [by_id[o.store_id] for o in order]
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
    hold: bool = False  # Step 6 two-step checkout: reserve and show the ETA, confirm within 5 minutes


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
    for rs in prep.ranked:  # shared rule: road-time ranking done in prepare() by domain.flow.rank_stores
        store = session.get(Store, rs.store_id)
        sp = session.begin_nested()
        o = _new_order(session, ctx, store, wanted, products, pref, loc, customer_id, rs, prep)
        short = SqlStockLedger(session, ctx.clock).try_reserve(store.id, o.id, wanted)  # all or nothing
        if short:
            sp.rollback()  # removes the order row and releases this store's row locks
            shortages[store.id] = short
            continue
        quote_s = None
        if ctx.settings.capacity_limit_enabled:
            # shared capacity limit (Step 3) for the first store that can fill the whole cart
            from app.domain.capacity import CapacityOutcome
            from app.services.capacity_live import decide_for_ex
            d, windows, committed, est_new, _, _ = decide_for_ex(session, ctx, o, store.id, prep.state)
            if ctx.settings.ruleset == "v2":  # Step 6: rain / shortage levels and unconfirmed later slots
                from app.services.recovery_live import intake_for, refuse_intake
                ik = intake_for(session, ctx, d, store.id, windows, committed, est_new)
                if d.outcome != CapacityOutcome.REFUSED_CAPACITY and not ik.accepted:
                    sp.rollback()  # nothing reserved
                    raise refuse_intake(ik, store.id, ctx.clock.now())
                if d.outcome == CapacityOutcome.REFUSED_CAPACITY and ik.outcome == "LATER_SLOT":
                    sp.rollback()
                    raise refuse_intake(ik, store.id, ctx.clock.now())
            if d.outcome == CapacityOutcome.REFUSED_CAPACITY:
                sp.rollback()  # nothing reserved
                raise Conflict(
                    "We cannot deliver this order on time right now, so it was not accepted. Please try again later.",
                    code="REFUSED_CAPACITY",
                    details={"store_id": store.id, "load": d.load, "reasons": list(d.reasons),
                             "quoted_eta_s": d.quoted_eta_s})
            o.routing_info = {**(o.routing_info or {}), "capacity": {
                "outcome": d.outcome.value, "load": d.load, "reasons": list(d.reasons), "quoted_eta_s": d.quoted_eta_s,
                "feasible_rider": d.feasible_rider, "stress_bypass": ctx.settings.capacity_stress_bypass}}
            quote_s = d.quoted_eta_s
        if req.hold and ctx.settings.ruleset == "v2":
            return _hold(session, ctx, sp, o, store, wanted, customer_id, prep.state, quote_s)
        return _confirm(session, ctx, sp, o, store, wanted, customer_id, prep.state, quote_s)

    raise Conflict(
        "No single store has every item in your cart. Remove or reduce the items listed.",
        code="NO_SINGLE_STORE",
        details={"shortages": shortages, "names": {s: products[s].name for s in skus},
                 "stores_without_travel_time": prep.unroutable},
    )


def _new_order(session, ctx, store, wanted, products, pref, loc, customer_id, rs: RankedStore,
               prep: CheckoutPrep) -> Order:
    now = ctx.clock.now()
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
    session.flush()
    return o


def _confirm(session, ctx, sp, o: Order, store, wanted, customer_id, state: ConditionState,
             quote_s: float | None = None) -> Order:
    if quote_s is not None:
        # the first ETA promised to the customer is the capacity quote (same as the simulator)
        now = ctx.clock.now()
        o.first_eta_at, o.first_eta_label = now + timedelta(seconds=quote_s), "quote"
        o.first_eta_info = {"source": "capacity_quote", "quoted_eta_s": quote_s, "condition": state.condition,
                            "condition_version": state.version, "computed_at": now.isoformat()}
    refresh_eta(session, ctx, o, state=state)
    _customer_eta(ctx, o, store.id, state, wanted)
    inv_version = session.execute(select(func.max(Inventory.version)).where(
        Inventory.store_id == store.id, Inventory.sku.in_(sorted(wanted)))).scalar() or 1
    emit_order(session, ctx, o, "OrderConfirmed", {"total_paise": o.total_paise})
    emit(session, ctx, E.INVENTORY, "StockReserved", entity_type="store_inventory", entity_id=store.id,
         version=inv_version, payload={"lines": wanted, "order_id": str(o.id)}, order_id=o.id, store_id=store.id)
    emit(session, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=o.id, version=o.version,
         payload={}, order_id=o.id, store_id=store.id, customer_id=customer_id)
    request_dispatch(session, ctx, o, "order_confirmed")
    audit(session, ctx, f"customer:{customer_id}", "order.place", "order", o.id, {"store_id": store.id})
    sp.commit()
    return o


def _hold(session, ctx, sp, o: Order, store, wanted, customer_id, state: ConditionState, quote_s: float | None) -> Order:
    """Step 6 two-step checkout, step 1: items reserved (all or nothing, done above), capacity ETA and choices shown.
    Nothing is picked or dispatched until the customer confirms; an unconfirmed hold is released after 5 minutes."""
    from app.services.step6_common import rules
    now = ctx.clock.now()
    if quote_s is not None:
        o.first_eta_at, o.first_eta_label = now + timedelta(seconds=quote_s), "quote"
        o.first_eta_info = {"source": "capacity_quote", "quoted_eta_s": quote_s, "condition": state.condition,
                            "condition_version": state.version, "computed_at": now.isoformat()}
    refresh_eta(session, ctx, o, state=state)
    _customer_eta(ctx, o, store.id, state, wanted)
    o.status, o.hold_expires_at = OrderStatus.HELD.value, now + timedelta(seconds=rules()["checkout"]["hold_s"])
    emit_order(session, ctx, o, "OrderHeld", {"total_paise": o.total_paise, "hold_expires_at": o.hold_expires_at.isoformat()})
    emit(session, ctx, E.INVENTORY, "StockReserved", entity_type="store_inventory", entity_id=store.id,
         version=1, payload={"lines": wanted, "order_id": str(o.id), "hold": True}, order_id=o.id, store_id=store.id)
    audit(session, ctx, f"customer:{customer_id}", "order.hold", "order", o.id, {"store_id": store.id})
    sp.commit()
    return o


def record_refusal(ctx, customer_id: str, location_id: str, code: str, details: dict, key: str = "") -> None:
    """A refused attempt (stock or capacity) leaves no order row, so it is recorded on its own (KPIs count it)."""
    from app.adapters.db.models import AuditLog
    try:
        with ctx.session_factory() as s, s.begin():
            s.add(AuditLog(at=ctx.clock.now(), actor=f"customer:{customer_id}", action="order.refused",
                           entity_type="checkout", entity_id=location_id,
                           detail={"code": code, "idempotency_key": key, **{k: v for k, v in details.items() if k in (
                               "store_id", "load", "reasons", "quoted_eta_s", "stores_without_travel_time")}},
                           trace_id=ctx.trace_id))
    except Exception:  # recording must never turn a clear refusal into a server error
        pass


_ETA = {"model": None, "failures": 0}


def _customer_eta(ctx, o: Order, store_id: str, state: ConditionState, wanted: dict) -> None:
    """Step 5 customer ETA (display only): formula first ETA + model correction, never physically impossible. Any
    problem -> the formula, labelled, counted; after 5 failures the model is switched off (circuit breaker)."""
    if not ctx.settings.eta_model_enabled or o.first_eta_at is None:
        return
    now = ctx.clock.now()
    info = o.eta_info or {}
    ride, hand = float(info.get("planned_travel_s") or 0.0), float(info.get("handover_s") or 0.0)
    source = "formula"
    corr = 0.0
    if _ETA["failures"] < 5:
        try:
            from app.services.faults import fail_if
            fail_if(ctx, "eta_model")  # drill: model failure -> formula ETA, labelled
            if _ETA["model"] is None:
                from app.ml.eta import EtaModel
                _ETA["model"] = EtaModel.load()
            loc = now.astimezone(ZoneInfo(ctx.settings.timezone))
            f = {"hour": loc.hour, "lines": len(wanted), "units": sum(wanted.values()), "planned_travel_s": ride,
                 "first_eta_s": (o.first_eta_at - now).total_seconds(), "store": store_id, "condition": state.condition}
            corr = _ETA["model"].correction(f)
            source = _ETA["model"].kind
        except Exception:
            _ETA["failures"] += 1
            source = "formula (model failed)"
    eta = max(o.first_eta_at + timedelta(seconds=corr), now + timedelta(seconds=hand + ride))
    o.customer_eta_at = eta
    o.customer_eta_info = {"source": source, "correction_s": round(corr, 1), "formula_first_eta": o.first_eta_at.isoformat()}
