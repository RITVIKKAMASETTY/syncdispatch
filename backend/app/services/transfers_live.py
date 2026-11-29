"""Step 6 live stock transfers (extra; shared rule: domain.transfers). Transfers prevent FUTURE shortages and never
replace immediate recovery.

Every 15 minutes (and after a low-stock alert) the conditions worker suggests transfers per SKU and store; a store
manager approves (re-checked with a version check), the sender's stock is reserved, the simulated stock vehicle
dispatches it (sender stock leaves at dispatch), and the receiver's stock is added only when received and shelved.
Cancel before dispatch releases the reservation; after dispatch the load is tracked until received. No transfers in
severe rain or over a road that cannot be proved open. Only ambient items move. Every change goes to inventory.events
through the outbox.
"""
from __future__ import annotations

import json
from datetime import timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Inventory, Order, OrderItem, Product, StockTransfer, Store
from app.adapters.routing.matrix import MatrixMiss
from app.domain import events as E
from app.domain import transfers as TR
from app.domain.errors import Conflict, NotFound
from app.services import closures_live, rain_live
from app.services.common import audit
from app.services.step6_common import ROOT, decision, rules
from app.services.travel import current_condition


def _cfg() -> dict:
    return rules()["transfers"]


@lru_cache
def _restock_times() -> list[int]:
    """The planned restock schedule (local seconds since midnight) from sim/config.json - a known plan."""
    cfg = json.loads((ROOT / "sim" / "config.json").read_text())
    return sorted(int(t.split(":")[0]) * 3600 + int(t.split(":")[1]) * 60 for t, _ in cfg["stock"]["restocks"])


def _travel(ctx, state, a: str, b: str):
    m = ctx.routing.matrix
    if m is None:
        return None
    try:
        leg = m.pair(ctx.planner.profile(state), a, b)
    except MatrixMiss:
        return None
    if leg is None or not closures_live.allowed(ctx, a, b, leg[1]):
        return None
    return (ctx.planner.planned(leg[0], state, ctx.clock.now()), leg[1])


def run_round(ctx) -> dict:
    c = _cfg()
    with ctx.session_factory() as s, s.begin():
        if not rain_live.new_trips_allowed(s):
            return {"skipped": "severe rain: no stock transfers"}
        open_ = s.execute(select(func.count()).select_from(StockTransfer).where(StockTransfer.state.in_(
            ["SUGGESTED", "APPROVED", "RESERVED", "IN_TRANSIT"]))).scalar()
        if open_:
            return {"skipped": "a transfer is still open (one stock vehicle)"}
        now = ctx.clock.now()
        state = current_condition(s)
        ambient = set(c["ambient_categories"])
        since = now - timedelta(hours=1)
        rows = s.execute(select(Order.store_id, OrderItem.sku, func.sum(OrderItem.qty)).join(
            OrderItem, OrderItem.order_id == Order.id).where(Order.created_at >= since).group_by(
            Order.store_id, OrderItem.sku)).all()
        cats = {p.sku: p.category for p in s.execute(select(Product)).scalars()}
        rate = {(st, sku): float(q) / 3600.0 for st, sku, q in rows if cats.get(sku) in ambient}
        skus = sorted({k[1] for k in rate})
        stores = [x for x in s.execute(select(Store.id).order_by(Store.id)).scalars()]
        incoming = {}
        for t in s.execute(select(StockTransfer).where(StockTransfer.state.in_(["APPROVED", "RESERVED", "IN_TRANSIT"]))).scalars():
            incoming[(t.to_store, t.sku)] = incoming.get((t.to_store, t.sku), 0) + t.qty
        loc = now.astimezone(ZoneInfo(ctx.settings.timezone))
        secs = loc.hour * 3600 + loc.minute * 60 + loc.second
        restocks = _restock_times()
        nxt = next((t for t in restocks if t > secs), None)
        horizon = (nxt - secs) if nxt is not None else max(0, 23 * 3600 - secs)
        pos = {}
        for st in stores:
            invs = {i.sku: i for i in s.execute(select(Inventory).where(Inventory.store_id == st,
                                                                         Inventory.sku.in_(skus))).scalars()}
            for sku in skus:
                i = invs.get(sku)
                r = rate.get((st, sku), 0.0)
                pos[(st, sku)] = TR.SkuPosition(st, sku, (i.on_hand - i.reserved) if i else 0, incoming.get((st, sku), 0),
                                                r * horizon, r, int(c["safety_stock_units"]),
                                                float(nxt - secs) if nxt is not None else None)
        costs = TR.TransferCosts(c["approval_s"], c["packing_s"], c["vehicle_wait_s"], c["shelving_s"],
                                 c["handling_cost_inr"], c["vehicle_cost_per_km_inr"], c["lost_order_value_inr"])
        props = TR.plan(pos, lambda a, b: _travel(ctx, state, a, b), costs, int(c["vehicle_capacity_units"]),
                        int(c["pack_size"]))
        if not props:
            return {"suggested": 0}
        p = props[0]
        t = StockTransfer(sku=p.sku, from_store=p.frm, to_store=p.to, qty=p.qty, state="SUGGESTED", version=1,
                          reasons=list(p.reasons), cost_inr=round(p.cost, 1), created_at=now)
        s.add(t)
        s.flush()
        emit(s, ctx, E.INVENTORY, "TransferSuggested", entity_type="stock_transfer", entity_id=t.id, version=1,
             payload={"sku": p.sku, "from": p.frm, "to": p.to, "qty": p.qty}, store_id=p.to)
        decision(s, ctx, "transfer", f"Suggest moving {p.qty} x {p.sku} from {p.frm} to {p.to}",
                 {"reasons": list(p.reasons), "benefit_inr": round(p.benefit, 1), "cost_inr": round(p.cost, 1),
                  "arrive_in_min": round(p.arrive_in_s / 60, 1),
                  "shortage_in_min": None if p.shortage_in_s is None else round(p.shortage_in_s / 60, 1)},
                 entity_type="stock_transfer", entity_id=t.id)
        return {"suggested": 1, "id": t.id}


def _get(session, tid: int, store_id: str | None, role: str) -> StockTransfer:
    t = session.get(StockTransfer, tid, with_for_update=True)
    if t is None or (store_id is not None and store_id not in (t.from_store, t.to_store)):
        raise NotFound("Transfer not found.")
    if role == "sender" and store_id is not None and store_id != t.from_store:
        raise NotFound("Transfer not found.")
    if role == "receiver" and store_id is not None and store_id != t.to_store:
        raise NotFound("Transfer not found.")
    return t


def _move(session, ctx, t: StockTransfer, to: str, version: int | None) -> None:
    if version is not None and version != t.version:
        raise Conflict("This transfer changed; reload and try again.", code="VERSION_CONFLICT")
    if not TR.can_move(t.state, to):
        raise Conflict(f"A {t.state.lower()} transfer cannot become {to.lower()}.", code="TRANSFER_STATE")
    t.state, t.version = to, t.version + 1
    emit(session, ctx, E.INVENTORY, f"Transfer{to.title().replace('_', '')}", entity_type="stock_transfer", entity_id=t.id,
         version=t.version, payload={"sku": t.sku, "from": t.from_store, "to": t.to_store, "qty": t.qty, "state": to},
         store_id=t.to_store)


def approve(session, ctx, tid: int, store_id: str, version: int | None, actor: str) -> StockTransfer:
    """Manager approval: re-check spare at the sender (version check), then reserve the sender's units."""
    t = _get(session, tid, store_id, "any")
    if not rain_live.new_trips_allowed(session):
        raise Conflict("No stock transfers in severe rain.", code="SEVERE_RAIN")
    inv = session.get(Inventory, (t.from_store, t.sku), with_for_update=True)
    spare = (inv.on_hand - inv.reserved) - int(_cfg()["safety_stock_units"]) if inv else 0
    if spare < t.qty:
        _move(session, ctx, t, "CANCELLED", version)
        t.cancelled_at = ctx.clock.now()
        raise Conflict(f"The sender no longer has {t.qty} spare (only {max(0, spare)}): cancelled.", code="NO_SPARE")
    _move(session, ctx, t, "APPROVED", version)
    t.approved_at = ctx.clock.now()
    inv.reserved += t.qty
    inv.version += 1
    _move(session, ctx, t, "RESERVED", None)
    audit(session, ctx, actor, "transfer.approve", "stock_transfer", t.id)
    return t


def dispatch(session, ctx, tid: int, store_id: str, version: int | None, actor: str) -> StockTransfer:
    t = _get(session, tid, store_id, "sender")
    if not rain_live.new_trips_allowed(session):
        raise Conflict("No stock transfers in severe rain.", code="SEVERE_RAIN")
    if _travel(ctx, current_condition(session), t.from_store, t.to_store) is None:
        raise Conflict("No route that avoids closed roads right now.", code="NO_SAFE_ROUTE")
    inv = session.get(Inventory, (t.from_store, t.sku), with_for_update=True)
    _move(session, ctx, t, "IN_TRANSIT", version)
    inv.reserved -= t.qty
    inv.on_hand -= t.qty  # sender stock leaves at dispatch
    inv.version += 1
    t.dispatched_at = ctx.clock.now()
    audit(session, ctx, actor, "transfer.dispatch", "stock_transfer", t.id)
    return t


def receive(session, ctx, tid: int, store_id: str, version: int | None, actor: str) -> StockTransfer:
    t = _get(session, tid, store_id, "receiver")
    _move(session, ctx, t, "RECEIVED", version)
    inv = session.get(Inventory, (t.to_store, t.sku), with_for_update=True)
    if inv is None:
        inv = Inventory(store_id=t.to_store, sku=t.sku, on_hand=0, reserved=0, version=1)
        session.add(inv)
    inv.on_hand += t.qty  # receiver stock only when received and shelved
    inv.version = (inv.version or 1) + 1
    t.received_at = ctx.clock.now()
    audit(session, ctx, actor, "transfer.receive", "stock_transfer", t.id)
    return t


def cancel(session, ctx, tid: int, store_id: str, version: int | None, actor: str) -> StockTransfer:
    t = _get(session, tid, store_id, "any")
    if t.state == "IN_TRANSIT":
        raise Conflict("Already dispatched: it is tracked until received (or returned).", code="IN_TRANSIT")
    was = t.state
    _move(session, ctx, t, "CANCELLED", version)
    if was == "RESERVED":
        inv = session.get(Inventory, (t.from_store, t.sku), with_for_update=True)
        inv.reserved -= t.qty
        inv.version += 1
    t.cancelled_at = ctx.clock.now()
    audit(session, ctx, actor, "transfer.cancel", "stock_transfer", t.id)
    return t


def listing(session, store_id: str | None) -> list[dict]:
    q = select(StockTransfer).order_by(StockTransfer.id.desc()).limit(50)
    out = []
    for t in session.execute(q).scalars():
        if store_id is not None and store_id not in (t.from_store, t.to_store):
            continue
        out.append({"id": t.id, "sku": t.sku, "from_store": t.from_store, "to_store": t.to_store, "qty": t.qty,
                    "state": t.state, "version": t.version, "reasons": t.reasons, "cost_inr": t.cost_inr,
                    "created_at": t.created_at.isoformat()})
    return out
