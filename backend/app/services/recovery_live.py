"""Step 6 live: two-step checkout holds, intake (rain / shortage / later slots), stock-out recovery, customer replies,
stopped riders and paused riders. The decisions are the SHARED rules (domain.intake, domain.recovery); this module
only gathers the numbers, applies the plan in the database and records 'Why this decision?'.

Safety of stock: every change locks inventory rows in SKU order and keeps reserved <= on_hand (database check).
Recovery keeps the old items reserved until the new ones are secured (except units confirmed missing). Replies and
timeouts are idempotent: the first of (reply, timeout) wins; later and duplicate replies are recorded, never applied.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select

from app.adapters.bus.outbox import emit
from app.adapters.db.ledgers import SqlStockLedger
from app.adapters.db.models import (Assignment, Inventory, Order, OrderItem, PickingTask, Product, RecoveryCase,
                                    Reservation, Rider, Shipment, Store)
from app.domain import events as E
from app.domain import intake as IN
from app.domain import recovery as RC
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.states import AssignmentStatus, OrderStatus, PickingStatus, RiderStatus
from app.services import rain_live, shortage_live
from app.services.common import (active_assignment, audit, bump, emit_order, raise_alert, request_dispatch,
                                 request_dispatch_for_waiting, set_rider_status)
from app.services.step6_common import decision, intake_rules, rules, shortage_rules
from app.services.travel import current_condition


# ----------------------------------------------------------------------------- intake (shared rule)
def intake_for(session, ctx, d, store_id: str, windows, committed: float, est_new: float) -> IN.IntakeDecision:
    rain = rain_live.current(session)
    sh = shortage_live.current(session)
    ir = intake_rules()
    slots = IN.slot_loads(ir, windows, committed, est_new, ctx.settings.capacity_window_s)
    return IN.decide(ir, d, rain.level, sh.level, store_id in (sh.critical_stores or []), slots,
                     shortage_rules().shortage_intake_max_load)


def refuse_intake(ik: IN.IntakeDecision, store_id: str, now) -> Conflict:
    if ik.outcome == "LATER_SLOT":
        at = now + timedelta(seconds=ik.later_slot_start_s)
        return Conflict("We cannot deliver right now. A later slot may be possible - it is NOT confirmed.",
                        code="LATER_SLOT_OFFERED",
                        details={"store_id": store_id, "reasons": list(ik.reasons), "later_slot_at": at.isoformat(),
                                 "later_slot_confirmed": False, "slot_load": ik.later_slot_load})
    return Conflict("Ordering is paused for now: we cannot deliver safely and on time. Please try again later.",
                    code="INTAKE_PAUSED", details={"store_id": store_id, "reasons": list(ik.reasons)})


# ----------------------------------------------------------------------------- two-step checkout
def confirm_hold(session, ctx, customer_id: str, order_id) -> Order:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    if o.status != OrderStatus.HELD.value:
        if o.status in (OrderStatus.CONFIRMED.value, OrderStatus.PICKING.value, OrderStatus.PACKED.value):
            return o  # a repeated confirm is harmless
        raise Conflict(f"This order is {o.status.lower()} and cannot be confirmed.", code="HOLD_NOT_OPEN")
    now = ctx.clock.now()
    if o.hold_expires_at is not None and now > o.hold_expires_at:
        _release_hold(session, ctx, o, "hold_expired")
        raise Conflict("The hold expired and the items were released. Please check out again.", code="HOLD_EXPIRED")
    if ctx.settings.capacity_limit_enabled:  # conditions may have changed while the customer was deciding
        from app.domain.capacity import CapacityOutcome
        from app.services.capacity_live import decide_for_ex
        d, windows, committed, est, _, _ = decide_for_ex(session, ctx, o, o.store_id, current_condition(session))
        ik = intake_for(session, ctx, d, o.store_id, windows, committed, est)
        if d.outcome == CapacityOutcome.REFUSED_CAPACITY or not ik.accepted:
            _release_hold(session, ctx, o, "capacity_changed_before_confirm")
            raise refuse_intake(ik, o.store_id, now)
    o.status, o.hold_expires_at = OrderStatus.CONFIRMED.value, None
    bump(o, ctx)
    emit_order(session, ctx, o, "OrderConfirmed", {"total_paise": o.total_paise, "two_step": True})
    emit(session, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=o.id, version=o.version,
         payload={}, order_id=o.id, store_id=o.store_id, customer_id=o.customer_id)
    request_dispatch(session, ctx, o, "order_confirmed")
    audit(session, ctx, f"customer:{customer_id}", "order.confirm_hold", "order", o.id)
    return o


def release_hold(session, ctx, customer_id: str, order_id) -> Order:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    if o.status != OrderStatus.HELD.value:
        return o
    _release_hold(session, ctx, o, "customer_released")
    return o


def _release_hold(session, ctx, o: Order, reason: str) -> None:
    lines = SqlStockLedger(session, ctx.clock).release(o.id)
    now = ctx.clock.now()
    o.status, o.cancelled_at, o.cancel_reason, o.hold_expires_at = OrderStatus.CANCELLED.value, now, reason, None
    o.eta_at, o.eta_label = None, "cancelled"
    bump(o, ctx)
    emit_order(session, ctx, o, "OrderStatusChanged", {"cancel_reason": reason})
    if lines:
        emit(session, ctx, E.INVENTORY, "StockReleased", entity_type="store_inventory", entity_id=o.store_id,
             version=o.version, payload={"lines": lines, "order_id": str(o.id), "reason": reason},
             order_id=o.id, store_id=o.store_id)


def expire_holds(ctx) -> int:
    n = 0
    with ctx.session_factory() as s, s.begin():
        now = ctx.clock.now()
        for o in s.execute(select(Order).where(Order.status == OrderStatus.HELD.value, Order.hold_expires_at < now)
                           .with_for_update(skip_locked=True)).scalars():
            _release_hold(s, ctx, o, "hold_expired")
            n += 1
    return n


# ----------------------------------------------------------------------------- stock helpers
def _inv(session, store_id: str, sku: str) -> Inventory:
    inv = session.get(Inventory, (store_id, sku), with_for_update=True)
    if inv is None:
        inv = Inventory(store_id=store_id, sku=sku, on_hand=0, reserved=0, version=1)
        session.add(inv)
        session.flush()
    return inv


def _release_lines(session, ctx, o: Order, store_id: str, lines: dict, reason: str) -> dict:
    out = {}
    now = ctx.clock.now()
    for sku in sorted(lines):
        rs = session.execute(select(Reservation).where(Reservation.order_id == o.id, Reservation.store_id == store_id,
                                                       Reservation.sku == sku, Reservation.status == "ACTIVE")
                             .with_for_update()).scalars().first()
        if rs is None:
            continue
        inv = _inv(session, store_id, sku)
        q = min(lines[sku], rs.qty)
        inv.reserved -= q
        inv.version += 1
        if q == rs.qty:
            rs.status = "RELEASED"
        else:
            rs.qty -= q
        rs.updated_at, rs.version = now, rs.version + 1
        out[sku] = q
    if out:
        emit(session, ctx, E.INVENTORY, "StockReleased", entity_type="store_inventory", entity_id=store_id,
             version=o.version, payload={"lines": out, "order_id": str(o.id), "reason": reason}, order_id=o.id,
             store_id=store_id)
    return out


def _reserve_lines(session, ctx, o: Order, store_id: str, lines: dict) -> dict:
    """All-or-nothing on extra lines for an order at a store (substitute). Returns shortfalls."""
    invs = {sku: _inv(session, store_id, sku) for sku in sorted(lines)}
    short = {sku: q - max(0, invs[sku].on_hand - invs[sku].reserved) for sku, q in lines.items()
             if invs[sku].on_hand - invs[sku].reserved < q}
    if short:
        return short
    now = ctx.clock.now()
    for sku in sorted(lines):
        invs[sku].reserved += lines[sku]
        invs[sku].version += 1
        session.add(Reservation(order_id=o.id, store_id=store_id, sku=sku, qty=lines[sku], status="ACTIVE",
                                created_at=now, updated_at=now))
    session.flush()
    emit(session, ctx, E.INVENTORY, "StockReserved", entity_type="store_inventory", entity_id=store_id, version=o.version,
         payload={"lines": lines, "order_id": str(o.id), "reason": "recovery"}, order_id=o.id, store_id=store_id)
    return {}


def _block_and_recount(session, ctx, o: Order, store_id: str, sku: str, qty: int) -> list[str]:
    """Confirmed missing: the record overstated the shelf. Write the units off (blocked until a recount), and recheck
    other orders holding the line: newest unpicked reservations give up what no longer exists."""
    inv = _inv(session, store_id, sku)
    w = min(qty, inv.on_hand - inv.reserved)
    excess = qty - w
    flagged = []
    if excess > 0:
        rows = session.execute(select(Reservation, Order).join(Order, Order.id == Reservation.order_id).where(
            Reservation.store_id == store_id, Reservation.sku == sku, Reservation.status == "ACTIVE",
            Order.status.in_([OrderStatus.HELD.value, OrderStatus.CONFIRMED.value]), Order.id != o.id)
            .order_by(Order.created_at.desc()).with_for_update(of=Reservation)).all()
        for rs, other in rows:
            if excess <= 0:
                break
            take = min(excess, rs.qty)
            _release_lines(session, ctx, other, store_id, {sku: take}, "recount_recheck")
            other.recovery_status = "RECHECK"
            flagged.append(str(other.id))
            excess -= take
        inv = _inv(session, store_id, sku)
        w = min(qty, inv.on_hand - inv.reserved)
    inv.on_hand -= max(0, w)
    inv.version += 1
    raise_alert(session, ctx, "recount_requested", f"Store {store_id}: {sku} short by {qty} on the shelf. Recount requested.",
                severity="warning", entity_type="store_inventory", entity_id=store_id,
                dedupe_key=f"recount:{store_id}:{sku}:{inv.version}")
    decision(session, ctx, "recovery", f"{sku} at {store_id}: {w} units blocked (confirmed missing), recount requested",
             {"confirmed_missing": qty, "found_by_order": str(o.id), "rechecked_orders": flagged},
             entity_type="store_inventory", entity_id=f"{store_id}/{sku}")
    return flagged


def recount(session, ctx, store_id: str, sku: str, counted: int, actor: str) -> Inventory:
    if counted < 0:
        raise ValidationFailed("A count cannot be negative.")
    inv = _inv(session, store_id, sku)
    if counted < inv.reserved:
        raise Conflict(f"Count {counted} is below the {inv.reserved} units held for orders: recheck those orders first.",
                       code="COUNT_BELOW_RESERVED")
    before = inv.on_hand
    inv.on_hand, inv.version = counted, inv.version + 1
    audit(session, ctx, actor, "inventory.recount", "store_inventory", f"{store_id}/{sku}", {"before": before, "after": counted})
    emit(session, ctx, E.INVENTORY, "StockRecounted", entity_type="store_inventory", entity_id=store_id, version=inv.version,
         payload={"sku": sku, "before": before, "after": counted}, store_id=store_id)
    return inv


# ----------------------------------------------------------------------------- recovery
def _take_back(session, ctx, o: Order, reason: str) -> None:
    """Remove an UNCOLLECTED order from its rider (never a bag being carried)."""
    a = active_assignment(session, o.id, lock=True)
    if a is None:
        return
    if a.status == AssignmentStatus.COLLECTED.value:
        raise Conflict("The bag is with the rider: it cannot be redirected.", code="BAG_COLLECTED")
    now = ctx.clock.now()
    a.status, a.version, a.ended_at, a.end_reason = AssignmentStatus.CANCELLED.value, a.version + 1, now, reason
    r = session.get(Rider, a.rider_id, with_for_update=True)
    if r.status == RiderStatus.BUSY.value:
        set_rider_status(session, ctx, r, RiderStatus.IDLE, reason=reason)
        r.idle_since = r.idle_since or now
    emit(session, ctx, E.ASSIGNMENTS, "AssignmentCancelled", entity_type="assignment", entity_id=a.id, version=a.version,
         payload={"status": a.status, "reason": reason}, order_id=o.id, rider_id=a.rider_id, store_id=o.store_id,
         customer_id=o.customer_id)


def _other_stores(session, ctx, o: Order, lines: dict, exclude: str) -> list[RC.StoreOption]:
    from app.domain.capacity import CapacityOutcome
    from app.services.capacity_live import decide_for_ex
    out = []
    state = current_condition(session)
    for st in session.execute(select(Store.id).order_by(Store.id)).scalars():
        if st == exclude or SqlStockLedger(session, ctx.clock).shortfalls(st, lines):
            continue
        d, windows, committed, est, _, _ = decide_for_ex(session, ctx, o, st, state)
        ik = intake_for(session, ctx, d, st, windows, committed, est)
        ok = d.outcome != CapacityOutcome.REFUSED_CAPACITY and ik.accepted and d.quoted_eta_s is not None
        out.append(RC.StoreOption(st, ok, d.quoted_eta_s, ",".join(ik.reasons)))
    return sorted(out, key=lambda x: (not x.passes, x.eta_s if x.eta_s is not None else 1e18, x.store_id))


def _situation(session, ctx, o: Order, missing: dict) -> RC.Situation:
    basket = {i.sku: i.qty for i in o.items}
    subs = {i.sku: i.substitute_sku for i in o.items if i.substitute_sku} if o.missing_item_mode == RC.SUBSTITUTE else {}
    av = {}
    for sku, sub in subs.items():
        if sku in missing:
            inv = session.get(Inventory, (o.store_id, sub))
            av[sub] = max(0, inv.on_hand - inv.reserved) if inv else 0
    others = _other_stores(session, ctx, o, basket, o.store_id)
    split = None
    if not any(x.passes for x in others) and rules()["recovery"]["two_store_split"]:
        sp = _other_stores(session, ctx, o, missing, o.store_id)
        if sp:
            split = RC.SplitOption(sp[0].store_id, dict(missing), sp[0].passes, sp[0].eta_s)
    return RC.Situation(o.missing_item_mode, o.missing_item_backup, basket, dict(missing), subs, av, tuple(others), split,
                        rain_live.new_trips_allowed(session) or active_assignment(session, o.id) is not None)


def report_missing(session, ctx, store_id: str, order_id, sku: str, qty: int, actor: str) -> dict:
    """The picker checked the shelf (<= 1 minute) and the item is missing or damaged."""
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.store_id != store_id:
        raise NotFound("Order not found.")
    if o.status not in (OrderStatus.CONFIRMED.value, OrderStatus.PICKING.value):
        raise Conflict("Only orders being picked can report a missing item.", code="NOT_PICKING")
    item = next((i for i in o.items if i.sku == sku), None)
    if item is None or not 1 <= qty <= item.qty:
        raise ValidationFailed("Report a quantity between 1 and the ordered quantity of an item in this order.")
    open_case = session.execute(select(RecoveryCase).where(RecoveryCase.order_id == o.id,
                                                           RecoveryCase.status == "ASKED")).scalars().first()
    if open_case is not None:
        raise Conflict("This order is already waiting for the customer's choice.", code="RECOVERY_OPEN")
    _release_lines(session, ctx, o, store_id, {sku: qty}, "confirmed_missing")
    _block_and_recount(session, ctx, o, store_id, sku, qty)
    missing = {sku: qty}
    sit = _situation(session, ctx, o, missing)
    plan = RC.plan(sit)
    audit(session, ctx, actor, "order.missing_item", "order", o.id, {"sku": sku, "qty": qty, "plan": plan.action})
    if plan.action in ("ASK", RC.HOLD_LATER):
        timeout = rules()["recovery"]["ask_timeout_s" if plan.action == "ASK" else "consent_timeout_s"]
        opts = plan.detail.get("options") if plan.action == "ASK" else ["YES", RC.CANCEL]
        c = RecoveryCase(order_id=o.id, store_id=store_id, status="ASKED", missing=missing,
                         plan={"action": plan.action, "detail": plan.detail, "reasons": list(plan.reasons)},
                         options=opts, default_choice=plan.detail.get("default", RC.CANCEL),
                         deadline_at=ctx.clock.now() + timedelta(seconds=timeout), created_at=ctx.clock.now(), replies=[])
        session.add(c)
        o.recovery_status = "ASKED"
        bump(o, ctx)
        emit_order(session, ctx, o, "RecoveryChoiceRequested", {"options": opts, "deadline_s": timeout,
                                                                "missing": missing})
        decision(session, ctx, "recovery", f"Order {str(o.id)[:8]}: asked the customer ({', '.join(opts)})",
                 {"reasons": list(plan.reasons), "default_after_timeout": c.default_choice, "timeout_s": timeout},
                 entity_type="order", entity_id=o.id)
        return {"action": "ASK", "options": opts, "deadline_s": timeout}
    res = _apply(session, ctx, o, plan, missing)
    return {"action": plan.action, **res}


def _apply(session, ctx, o: Order, plan: RC.Plan, missing: dict) -> dict:
    now = ctx.clock.now()
    why = {"reasons": list(plan.reasons), "consent": plan.consent, "missing": missing}
    if plan.action == RC.SUBSTITUTE:
        lines = {plan.detail["lines"][k]: q for k, q in missing.items()}
        if _reserve_lines(session, ctx, o, o.store_id, lines):
            plan = RC._rest_or_cancel(_situation(session, ctx, o, missing), o.missing_item_backup or RC.CANCEL,
                                      "saved choice", "substitute no longer available")
            return _apply(session, ctx, o, plan, missing)
        prices = {p.sku: p for p in session.execute(select(Product).where(Product.sku.in_(list(lines)))).scalars()}
        for k, q in missing.items():
            it = next(i for i in o.items if i.sku == k)
            sub = plan.detail["lines"][k]
            if it.qty == q:
                session.delete(it)
            else:
                it.qty -= q
            ex = next((i for i in o.items if i.sku == sub), None)
            if ex is not None:
                ex.qty += q
            else:
                session.add(OrderItem(order_id=o.id, sku=sub, name=prices[sub].name, qty=q, price_paise=prices[sub].price_paise))
        o.substituted, o.recovery_status = True, "SUBSTITUTED"
        session.flush()
        o.total_paise = sum(i.price_paise * i.qty for i in session.execute(select(OrderItem).where(
            OrderItem.order_id == o.id)).scalars())
        effect = {"substitutes": plan.detail["lines"], "price_effect": "charged at the substitute's price (no real payment)"}
    elif plan.action == RC.MOVE:
        to = plan.detail["store_id"]
        basket = {i.sku: i.qty for i in o.items}
        if SqlStockLedger(session, ctx.clock).try_reserve(to, o.id, basket):  # reserve there BEFORE releasing here
            plan = RC.Plan(RC.SEND_REST if (o.missing_item_backup or o.missing_item_mode) == RC.SEND_REST else RC.CANCEL,
                           {}, "saved choice", ("target store lost the stock",))
            return _apply(session, ctx, o, plan, missing)
        old = o.store_id
        held = {rs.sku: rs.qty for rs in session.execute(select(Reservation).where(
            Reservation.order_id == o.id, Reservation.store_id == old, Reservation.status == "ACTIVE")).scalars()}
        _release_lines(session, ctx, o, old, held, "moved_to_other_store")  # picked items go back after checking
        _take_back(session, ctx, o, "order_moved_to_other_store")
        o.store_id, o.status, o.picking_started_at, o.recovery_status = to, OrderStatus.CONFIRMED.value, None, "MOVED"
        for i in o.items:
            i.picked = False
        t = session.execute(select(PickingTask).where(PickingTask.order_id == o.id).with_for_update()).scalars().first()
        if t is not None:
            t.store_id, t.status, t.started_at, t.version = to, PickingStatus.NEW.value, None, t.version + 1
        request_dispatch(session, ctx, o, "recovery_moved")
        effect = {"from": old, "to": to, "eta_s": plan.detail.get("eta_s")}
    elif plan.action == RC.SPLIT:
        to = plan.detail["store_id"]
        lines = {k: int(v) for k, v in plan.detail["lines"].items()}
        child = _new_shipment_order(session, ctx, o, to, lines, "split", plan.consent, operator_approved=False)
        if child is None:
            return _apply(session, ctx, o, RC.Plan(RC.SEND_REST, {}, "saved choice", ("split store lost the stock",)), missing)
        _drop_lines(session, o, missing)
        o.recovery_status = "SPLIT"
        effect = {"second_store": to, "shipment_order": str(child.id), "finishes": "when the last part arrives"}
    elif plan.action == RC.SEND_REST:
        _drop_lines(session, o, missing)
        o.partial, o.recovery_status = True, "SEND_REST"
        effect = {"dropped": missing}
    elif plan.action == "DEFER":
        from app.services import cancellation
        cancellation.cancel_order(session, ctx, o.id, actor="recovery", reason="stock_out_later_time_requested")
        o.recovery_status = "DEFERRED"
        effect = {"later_time": "requested (not delivered in this project)"}
    else:
        from app.services import cancellation
        cancellation.cancel_order(session, ctx, o.id, actor="recovery", reason="stock_out_cancelled")
        o.recovery_status = "CANCELLED"
        effect = {"cancelled": True}
    bump(o, ctx)
    emit_order(session, ctx, o, "OrderRecovered", {"action": plan.action, **{k: v for k, v in effect.items() if k != "price_effect"}})
    decision(session, ctx, "recovery", f"Order {str(o.id)[:8]}: {plan.action}", why, entity_type="order", entity_id=o.id,
             effect=effect, detected_at=now)
    return effect


def _drop_lines(session, o: Order, missing: dict) -> None:
    for k, q in missing.items():
        it = next((i for i in o.items if i.sku == k), None)
        if it is None:
            continue
        if it.qty <= q:
            session.delete(it)
        else:
            it.qty -= q
    session.flush()


def _new_shipment_order(session, ctx, parent: Order, store_id: str, lines: dict, kind: str, consent: str,
                        operator_approved: bool) -> Order | None:
    now = ctx.clock.now()
    prices = {p.sku: p for p in session.execute(select(Product).where(Product.sku.in_(list(lines)))).scalars()}
    child = Order(customer_id=parent.customer_id, store_id=store_id, status=OrderStatus.CONFIRMED.value, version=1,
                  delivery_lat=parent.delivery_lat, delivery_lng=parent.delivery_lng, delivery_label=parent.delivery_label,
                  delivery_point_id=parent.delivery_point_id, total_paise=sum(prices[k].price_paise * q for k, q in lines.items()),
                  missing_item_mode=RC.SEND_REST, missing_item_backup=None, created_at=now, updated_at=now,
                  trace_id=ctx.trace_id, parent_order_id=parent.id, routing_info={"shipment_of": str(parent.id), "kind": kind})
    session.add(child)
    session.flush()
    for k in sorted(lines):
        session.add(OrderItem(order_id=child.id, sku=k, name=prices[k].name, qty=lines[k], price_paise=prices[k].price_paise))
    session.flush()
    if SqlStockLedger(session, ctx.clock).try_reserve(store_id, child.id, lines):
        session.delete(child)
        return None
    session.add(Shipment(order_id=parent.id, child_order_id=child.id, store_id=store_id, kind=kind, status="OPEN",
                         lines=lines, consent=consent, operator_approved=operator_approved, created_at=now))
    emit_order(session, ctx, child, "OrderConfirmed", {"shipment_of": str(parent.id), "kind": kind})
    emit(session, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=child.id, version=child.version,
         payload={}, order_id=child.id, store_id=store_id, customer_id=child.customer_id)
    request_dispatch(session, ctx, child, f"{kind}_shipment")
    return child


def customer_reply(session, ctx, customer_id: str, order_id, choice: str) -> dict:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    c = session.execute(select(RecoveryCase).where(RecoveryCase.order_id == o.id).order_by(
        RecoveryCase.created_at.desc()).with_for_update()).scalars().first()
    if c is None:
        raise NotFound("Nothing to answer for this order.")
    now = ctx.clock.now()
    rec = {"at": now.isoformat(), "choice": choice}
    if c.status != "ASKED" or now > c.deadline_at:
        c.replies = list(c.replies or []) + [{**rec, "applied": False, "why": "already decided or after the timeout"}]
        return {"applied": False, "decision": c.decision, "why": "already decided or after the timeout"}
    if choice not in (c.options or []):
        raise ValidationFailed(f"Choose one of: {', '.join(c.options or [])}.")
    c.replies = list(c.replies or []) + [{**rec, "applied": True}]
    return _resolve(session, ctx, o, c, choice, "customer reply")


def _resolve(session, ctx, o: Order, c: RecoveryCase, choice: str | None, consent: str) -> dict:
    c.status, c.decided_at, c.version = "RESOLVED", ctx.clock.now(), c.version + 1
    sit = _situation(session, ctx, o, dict(c.missing))
    if c.plan["action"] == RC.HOLD_LATER:
        plan = RC.Plan("DEFER" if choice == "YES" else RC.CANCEL, {}, consent, ("later time",))
    else:
        if choice == RC.MOVE and not any(x.passes for x in sit.other_stores):
            choice, consent = None, "timeout backup"
        if choice == RC.SPLIT and not (sit.split and sit.split.passes):
            choice, consent = None, "timeout backup"
        plan = RC.resolve(sit, RC.Plan("ASK", c.plan["detail"]), choice)
        if plan.action == RC.HOLD_LATER:  # cannot send the rest safely: ask for a later time (no reply -> cancel)
            c.status = "RESOLVED"
            n = RecoveryCase(order_id=o.id, store_id=o.store_id, status="ASKED", missing=dict(c.missing),
                             plan={"action": RC.HOLD_LATER, "detail": plan.detail, "reasons": list(plan.reasons)},
                             options=["YES", RC.CANCEL], default_choice=RC.CANCEL,
                             deadline_at=ctx.clock.now() + timedelta(seconds=rules()["recovery"]["consent_timeout_s"]),
                             created_at=ctx.clock.now(), replies=[])
            session.add(n)
            return {"applied": True, "decision": "LATER_TIME_ASKED"}
    c.decision, c.consent = plan.action, plan.consent
    o.recovery_status = plan.action
    return {"applied": True, "decision": plan.action, **_apply(session, ctx, o, plan, dict(c.missing))}


def expire_cases(ctx) -> int:
    """Timeouts: the saved backup (never undone by a later reply)."""
    n = 0
    with ctx.session_factory() as s, s.begin():
        now = ctx.clock.now()
        for c in s.execute(select(RecoveryCase).where(RecoveryCase.status == "ASKED", RecoveryCase.deadline_at < now)
                           .with_for_update(skip_locked=True)).scalars().all():
            o = s.get(Order, c.order_id, with_for_update=True)
            _resolve(s, ctx, o, c, None, "timeout backup")
            n += 1
    return n


def recovery_for_customer(session, customer_id: str, order_id) -> dict:
    o = session.get(Order, uuid.UUID(str(order_id)))
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    c = session.execute(select(RecoveryCase).where(RecoveryCase.order_id == o.id).order_by(
        RecoveryCase.created_at.desc())).scalars().first()
    ships = session.execute(select(Shipment).where(Shipment.order_id == o.id)).scalars().all()
    return {"recovery_status": o.recovery_status, "substituted": o.substituted, "partial": o.partial,
            "case": None if c is None else {"status": c.status, "options": c.options, "missing": c.missing,
                                            "default": c.default_choice,
                                            "deadline_at": c.deadline_at.isoformat() if c.deadline_at else None,
                                            "decision": c.decision, "consent": c.consent},
            "shipments": [{"kind": x.kind, "store_id": x.store_id, "status": x.status, "lines": x.lines,
                           "order_id": str(x.child_order_id)} for x in ships]}


# ----------------------------------------------------------------------------- riders: pause / stop / bag decision
def pause_rider(session, ctx, rider_id: str, minutes: float) -> Rider:
    if not 5 <= minutes <= 60:
        raise ValidationFailed("A pause lasts 5 to 60 minutes.")
    r = session.get(Rider, rider_id, with_for_update=True)
    if r is None:
        raise NotFound("Rider not found.")
    if r.status != RiderStatus.IDLE.value:
        raise Conflict("Pause when you are free (no active task). Declining an offer has no penalty.", code="NOT_IDLE")
    r.paused_until = ctx.clock.now() + timedelta(minutes=minutes)
    audit(session, ctx, f"rider:{rider_id}", "rider.pause", "rider", rider_id, {"minutes": minutes})
    return r


def resume_rider(session, ctx, rider_id: str) -> Rider:
    r = session.get(Rider, rider_id, with_for_update=True)
    if r is None:
        raise NotFound("Rider not found.")
    r.paused_until = None
    request_dispatch_for_waiting(session, ctx, "rider_resumed")
    return r


def stop_rider(session, ctx, rider_id: str) -> dict:
    """The rider has to stop: no new work. An uncollected bag is released and re-assigned; a collected bag stays
    tracked and the operator checks on the rider (no duplicate without operator approval and customer consent)."""
    r = session.get(Rider, rider_id, with_for_update=True)
    if r is None:
        raise NotFound("Rider not found.")
    now = ctx.clock.now()
    r.stopped_at = now
    out = {"released": [], "with_rider": []}
    for a in session.execute(select(Assignment).where(Assignment.rider_id == rider_id, Assignment.status.in_(
            ["OFFERED", "ACCEPTED", "AT_STORE", "COLLECTED"])).with_for_update()).scalars().all():
        o = session.get(Order, a.order_id, with_for_update=True)
        if a.status == AssignmentStatus.COLLECTED.value:
            o.recovery_status = "BAG_WITH_STOPPED_RIDER"
            bump(o, ctx)
            emit_order(session, ctx, o, "OrderDelayed", {"reason": "rider_stopped"})
            raise_alert(session, ctx, "bag_with_stopped_rider", f"Rider {r.name} stopped with a collected bag "
                        f"(order {str(o.id)[:8]}). Check on the rider; decide duplicate (needs customer consent) or cancel.",
                        severity="critical", entity_type="order", entity_id=o.id, rider_id=r.id,
                        dedupe_key=f"bag_stop:{a.id}")
            out["with_rider"].append(str(o.id))
        else:
            a.status, a.version, a.ended_at, a.end_reason = AssignmentStatus.CANCELLED.value, a.version + 1, now, "rider_stopped"
            emit(session, ctx, E.ASSIGNMENTS, "AssignmentCancelled", entity_type="assignment", entity_id=a.id,
                 version=a.version, payload={"status": a.status, "reason": "rider_stopped"}, order_id=o.id,
                 rider_id=r.id, store_id=o.store_id, customer_id=o.customer_id)
            request_dispatch(session, ctx, o, "rider_stopped")
            out["released"].append(str(o.id))
    if r.status in (RiderStatus.IDLE.value, RiderStatus.BUSY.value, RiderStatus.RETURNING.value, RiderStatus.ON_BREAK.value):
        set_rider_status(session, ctx, r, RiderStatus.OFF_DUTY, reason="rider_stopped")
    audit(session, ctx, f"rider:{rider_id}", "rider.stop", "rider", rider_id, out)
    decision(session, ctx, "shortage", f"Rider {r.name} stopped", out, entity_type="rider", entity_id=rider_id)
    return out


def bag_decision(session, ctx, order_id, action: str, customer_consent: bool, actor: str) -> dict:
    o = session.get(Order, uuid.UUID(str(order_id)), with_for_update=True)
    if o is None or o.recovery_status != "BAG_WITH_STOPPED_RIDER":
        raise NotFound("No bag waiting for an operator decision on this order.")
    now = ctx.clock.now()
    a = active_assignment(session, o.id, lock=True)
    if a is not None:
        a.status, a.version, a.ended_at, a.end_reason = AssignmentStatus.CANCELLED.value, a.version + 1, now, "bag_written_off"
    if action == "duplicate":
        if not customer_consent:
            raise Conflict("A duplicate needs the customer's consent.", code="NO_CONSENT")
        lines = {i.sku: i.qty for i in o.items}
        opts = [x for x in _other_stores(session, ctx, o, lines, exclude="") if x.passes]
        if not opts:
            raise Conflict("No store can send a duplicate safely and on time now.", code="NO_SAFE_DUPLICATE")
        child = _new_shipment_order(session, ctx, o, opts[0].store_id, lines, "duplicate", "customer reply",
                                    operator_approved=True)
        if child is None:
            raise Conflict("The store lost the stock; try again.", code="NO_SAFE_DUPLICATE")
        o.recovery_status = "DUPLICATE_SENT"
        res = {"duplicate_order": str(child.id), "store_id": opts[0].store_id}
    else:
        o.status, o.cancelled_at, o.cancel_reason, o.recovery_status = (OrderStatus.CANCELLED.value, now,
                                                                         "rider_stopped_bag_lost", "CANCELLED")
        res = {"cancelled": True}
    bump(o, ctx)
    emit_order(session, ctx, o, "OrderStatusChanged", {"reason": "bag_decision", **res})
    audit(session, ctx, actor, "order.bag_decision", "order", o.id, {"action": action, "consent": customer_consent})
    decision(session, ctx, "recovery", f"Order {str(o.id)[:8]}: bag with stopped rider -> {action}",
             {"operator": actor, "customer_consent": customer_consent}, entity_type="order", entity_id=o.id, effect=res)
    return res
