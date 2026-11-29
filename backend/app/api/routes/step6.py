"""Step 6 routes (ruleset v2): rain, shortage, closures, two-step checkout, stock-out recovery, transfers, judge test
buttons and 'Why this decision?'. Role access is checked on the server: a customer sees only their own orders, a store
only its own orders, stock and transfers, a rider only their own state; operations see everything."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.db.models import Alert, Order, RecoveryCase, Rider, Step6Decision
from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import (BagDecisionIn, CheckoutIn, ClosureCheckIn, ErrorResponse, JudgeIn, MissingItemIn, OrderOut,
                             PauseIn, RecountIn, RecoveryReplyIn, RoadReportIn, TransferActionIn, WeatherIn)
from app.domain.errors import Conflict, NotFound
from app.domain.states import OrderStatus, RiderStatus
from app.services import (checkout, closures_live, judge, queries, rain_live, recovery_live, shortage_live,
                          transfers_live)
from app.services.step6_common import rules

router = APIRouter(tags=["step 6: rain, shortage, recovery, transfers"])
ERR = {400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse},
       409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}
customer, store, rider, ops = require("customer"), require("store"), require("rider"), require("ops")


def _levels(session) -> dict:
    r, sh = rain_live.current(session), shortage_live.current(session)
    return {"rain_level": r.level, "rain_prepare": r.prepare, "weather_stale": r.stale, "last_mm": r.last_mm,
            "rain_since": r.since_at.isoformat() if r.since_at else None, "rain_reasons": r.reasons or [],
            "shortage_level": sh.level, "shortage_reasons": sh.reasons or [], "shortage_ratio": sh.ratio,
            "load": sh.load, "critical_stores": sh.critical_stores or [], "new_trips_allowed": r.level != "SEVERE"}


# ----------------------------------------------------------------------------- customer
@router.get("/customer/conditions", responses=ERR)
def customer_conditions(_: Principal = Depends(customer), session: Session = Depends(get_session)):
    lv = _levels(session)
    msgs = []
    if lv["rain_level"] in ("LIGHT", "HEAVY"):
        msgs.append("It is raining: delivery times shown before you order already include slower, safer riding.")
    if lv["rain_level"] == "HEAVY":
        msgs.append("Heavy rain: please meet the rider somewhere covered if you can (a lobby or porch).")
    if lv["rain_level"] == "SEVERE":
        msgs.append("Severe rain: no immediate deliveries right now. You may be offered an unconfirmed later slot.")
    if lv["rain_prepare"]:
        msgs.append("Heavy rain is likely soon: delivery may take longer.")
    if lv["shortage_level"] in ("SHORTAGE", "CRITICAL"):
        msgs.append("We have fewer riders than planned: some orders may not be accepted right now.")
    return {"rain_level": lv["rain_level"], "messages": msgs, "you_can_cancel_before_pickup": True,
            "eta_updates_from_min": 3}


@router.post("/customer/checkout/hold", response_model=OrderOut, status_code=201, responses=ERR)
def hold(body: CheckoutIn, request: Request, p: Principal = Depends(customer), key: str = Depends(idempotency_key),
         ctx=Depends(get_ctx)):
    """Two-step checkout, step 1: items reserved (all or nothing) and the capacity ETA shown. Confirm within 5 min."""
    req = checkout.CheckoutInput(location_id=body.location_id,
                                 items=[checkout.CartLine(i.sku, i.qty, i.substitute_sku) for i in body.items],
                                 missing_item_mode=body.missing_item_mode, missing_item_backup=body.missing_item_backup,
                                 hold=True)
    for attempt in range(3):
        prep = checkout.prepare(ctx, body.location_id)

        def fn(s, c, prep=prep):
            o = checkout.place_order(s, c, p.subject, req, prep)
            s.flush()
            return queries.orders_out(s, [o], c.clock.now())[0]
        try:
            return run_command(request, ctx, p, key, {**body.model_dump(), "hold": True}, fn, status=201)
        except checkout.StaleRouting:
            if attempt == 2:
                raise
        except Conflict as e:
            if e.code in ("NO_SINGLE_STORE", "REFUSED_CAPACITY", "LATER_SLOT_OFFERED", "INTAKE_PAUSED"):
                checkout.record_refusal(ctx, p.subject, body.location_id, e.code, e.details, key)
            raise


@router.post("/customer/orders/{order_id}/confirm", response_model=OrderOut, responses=ERR)
def confirm(order_id: str, request: Request, p: Principal = Depends(customer), key: str = Depends(idempotency_key),
            ctx=Depends(get_ctx)):
    def fn(s, c):
        o = recovery_live.confirm_hold(s, c, p.subject, order_id)
        s.flush()
        return queries.orders_out(s, [o], c.clock.now())[0]
    return run_command(request, ctx, p, key, {"order_id": order_id, "a": "confirm"}, fn)


@router.post("/customer/orders/{order_id}/release", response_model=OrderOut, responses=ERR)
def release(order_id: str, request: Request, p: Principal = Depends(customer), key: str = Depends(idempotency_key),
            ctx=Depends(get_ctx)):
    def fn(s, c):
        o = recovery_live.release_hold(s, c, p.subject, order_id)
        s.flush()
        return queries.orders_out(s, [o], c.clock.now())[0]
    return run_command(request, ctx, p, key, {"order_id": order_id, "a": "release"}, fn)


@router.get("/customer/orders/{order_id}/recovery", responses=ERR)
def my_recovery(order_id: str, p: Principal = Depends(customer), session: Session = Depends(get_session)):
    return recovery_live.recovery_for_customer(session, p.subject, order_id)


@router.post("/customer/orders/{order_id}/recovery/reply", responses=ERR)
def reply(order_id: str, body: RecoveryReplyIn, request: Request, p: Principal = Depends(customer),
          key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return run_command(request, ctx, p, key, {"order_id": order_id, "choice": body.choice},
                       lambda s, c: recovery_live.customer_reply(s, c, p.subject, order_id, body.choice))


# ----------------------------------------------------------------------------- store
@router.get("/store/conditions", responses=ERR)
def store_conditions(p: Principal = Depends(store), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    lv = _levels(session)
    tips = []
    if lv["rain_level"] in ("HEAVY", "SEVERE") or lv["rain_prepare"]:
        tips += ["Plan pickers for slower collection; time packing to likely rider arrival (suggestion only).",
                 "Use waterproof bags.", "Keep a dry pickup area by the door."]
    if lv["rain_level"] == "SEVERE":
        tips.append("Severe rain: no new trips. Keep packed bags dry; riders will collect when it is safe.")
    if p.subject in lv["critical_stores"]:
        tips.append("No rider can reach this store in time: new immediate orders here are paused.")
    now = ctx.clock.now()
    packed = session.execute(select(Order).where(Order.store_id == p.subject, Order.status == OrderStatus.PACKED.value)).scalars().all()
    waiting = sorted(((now - o.packed_at).total_seconds() for o in packed if o.packed_at and o.rider_assigned_at is None),
                     reverse=True)
    return {**{k: lv[k] for k in ("rain_level", "rain_prepare", "shortage_level", "weather_stale")}, "tips": tips,
            "packed_waiting_for_rider": len(waiting), "oldest_packed_wait_min": round(waiting[0] / 60, 1) if waiting else 0,
            "packing_suggestion": "Pack to likely rider arrival; the picking order and start times stay as they are."}


@router.post("/store/orders/{order_id}/missing", responses=ERR)
def missing(order_id: str, body: MissingItemIn, request: Request, p: Principal = Depends(store),
            key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    """After the shelf check (up to 1 minute): the item is missing or damaged. The shared recovery rule decides."""
    if not body.shelf_checked:
        raise Conflict("Check the shelf first (up to 1 minute).", code="SHELF_CHECK_FIRST")
    return run_command(request, ctx, p, key, {"order_id": order_id, **body.model_dump()},
                       lambda s, c: recovery_live.report_missing(s, c, p.subject, order_id, body.sku, body.qty,
                                                                 f"store:{p.subject}"))


@router.post("/store/inventory/{sku}/recount", responses=ERR)
def recount_sku(sku: str, body: RecountIn, request: Request, p: Principal = Depends(store),
                key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    def fn(s, c):
        inv = recovery_live.recount(s, c, p.subject, sku, body.counted, f"store:{p.subject}")
        return {"sku": sku, "on_hand": inv.on_hand, "reserved": inv.reserved, "available": inv.on_hand - inv.reserved}
    return run_command(request, ctx, p, key, {"sku": sku, "counted": body.counted}, fn)


@router.get("/store/transfers", responses=ERR)
def my_transfers(p: Principal = Depends(store), session: Session = Depends(get_session)):
    return {"transfers": transfers_live.listing(session, p.subject)}


@router.post("/store/transfers/{tid}/{action}", responses=ERR)
def transfer_action(tid: int, action: str, request: Request, body: TransferActionIn | None = None,
                    p: Principal = Depends(store), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    fns = {"approve": transfers_live.approve, "dispatch": transfers_live.dispatch, "receive": transfers_live.receive,
           "cancel": transfers_live.cancel}
    if action not in fns:
        raise NotFound("Unknown transfer action.")
    v = body.version if body else None

    def fn(s, c):
        t = fns[action](s, c, tid, p.subject, v, f"store:{p.subject}")
        return {"id": t.id, "state": t.state, "version": t.version}
    return run_command(request, ctx, p, key, {"tid": tid, "action": action, "version": v}, fn)


# ----------------------------------------------------------------------------- rider
@router.get("/rider/conditions", responses=ERR)
def rider_conditions(p: Principal = Depends(rider), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    lv = _levels(session)
    r = session.get(Rider, p.subject)
    if r is None:
        raise NotFound("Rider not found.")
    busy = r.status in (RiderStatus.BUSY.value, RiderStatus.RETURNING.value)
    msgs = []
    if lv["rain_level"] in ("LIGHT", "HEAVY", "SEVERE") or lv["rain_prepare"]:
        msgs.append("Rain gear check: jacket, covered phone, lights on. Ride at the planned pace - never faster.")
    if lv["rain_level"] == "HEAVY":
        msgs.append("Heavy rain: one order per trip, extra time for handover. You may pause or refuse without penalty.")
    if lv["rain_level"] == "SEVERE" and busy:
        msgs.append("SEVERE RAIN: stop only where it is safe and wait under shelter. Waiting time is paid. "
                    "Continue only when the app shows a safe route.")
    now = ctx.clock.now()
    return {"rain_level": lv["rain_level"], "messages": msgs, "no_countdown": True, "breaks_kept": True,
            "paused_until": r.paused_until.isoformat() if r.paused_until and r.paused_until > now else None,
            "stopped": r.stopped_at is not None,
            "closures": [{"section_id": c["section_id"], "name": c["name"], "status": c["status"]}
                         for c in closures_live.overview(session)]}


@router.post("/rider/pause", responses=ERR)
def pause(body: PauseIn, request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
          ctx=Depends(get_ctx)):
    def fn(s, c):
        r = recovery_live.pause_rider(s, c, p.subject, body.minutes)
        return {"paused_until": r.paused_until.isoformat()}
    return run_command(request, ctx, p, key, body.model_dump(), fn)


@router.post("/rider/resume", responses=ERR)
def resume(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return run_command(request, ctx, p, key, {"a": "resume"},
                       lambda s, c: {"paused_until": recovery_live.resume_rider(s, c, p.subject).paused_until})


@router.post("/rider/road-report", responses=ERR)
def road_report(body: RoadReportIn, request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
                ctx=Depends(get_ctx)):
    def fn(s, c):
        r = closures_live.rider_report(s, c, p.subject, body.section_id)
        return {"section_id": r.section_id, "status": r.status}
    return run_command(request, ctx, p, key, body.model_dump(), fn)


@router.post("/rider/stop", responses=ERR)
def stop(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    """I have to stop: no new work. A collected bag stays tracked; operations will check on you."""
    return run_command(request, ctx, p, key, {"a": "stop"}, lambda s, c: recovery_live.stop_rider(s, c, p.subject))


# ----------------------------------------------------------------------------- operations
@router.get("/ops/step6", responses=ERR)
def ops_step6(_: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    now = ctx.clock.now()
    lv = _levels(session)
    paused = [{"id": r.id, "name": r.name, "until": r.paused_until.isoformat()} for r in session.execute(
        select(Rider).where(Rider.paused_until > now)).scalars()]
    stopped = [{"id": r.id, "name": r.name, "at": r.stopped_at.isoformat()} for r in session.execute(
        select(Rider).where(Rider.stopped_at.is_not(None))).scalars()]
    delayed = session.execute(select(Order.dispatch_wait_reason, func.count()).where(
        Order.dispatch_waiting_since.is_not(None), Order.status.in_(["CONFIRMED", "PICKING", "PACKED"]))
        .group_by(Order.dispatch_wait_reason)).all()
    alerts = [{"kind": a.kind, "severity": a.severity, "message": a.message, "at": a.created_at.isoformat()}
              for a in session.execute(select(Alert).where(Alert.created_at >= now - timedelta(hours=2),
                                                           Alert.severity.in_(["critical", "warning"]))
                                       .order_by(Alert.created_at.desc()).limit(30)).scalars()]
    cases = [{"order_id": str(c.order_id), "status": c.status, "options": c.options, "missing": c.missing,
              "decision": c.decision, "consent": c.consent,
              "deadline_at": c.deadline_at.isoformat() if c.deadline_at else None}
             for c in session.execute(select(RecoveryCase).order_by(RecoveryCase.created_at.desc()).limit(20)).scalars()]
    bags = [str(o.id) for o in session.execute(select(Order).where(Order.recovery_status == "BAG_WITH_STOPPED_RIDER")).scalars()]
    holds = session.execute(select(func.count()).select_from(Order).where(Order.status == OrderStatus.HELD.value)).scalar()
    return {**lv, "closures": closures_live.overview(session), "paused_riders": paused, "stopped_riders": stopped,
            "delayed_orders": {k or "unknown": n for k, n in delayed}, "safety_alerts": alerts, "holds_open": holds,
            "recovery_cases": cases, "bags_waiting_decision": bags,
            "transfers": transfers_live.listing(session, None)[:20], "timeline": _timeline(session, 40),
            "judge_buttons_enabled": judge.live_run(session) is not None, "judge_kinds": list(judge.KINDS),
            "rules_version": rules()["ruleset_version"]}


def _timeline(session, limit: int) -> list[dict]:
    return [{"at": d.at.isoformat(), "kind": d.kind, "summary": d.summary, "entity_type": d.entity_type,
             "entity_id": d.entity_id, "detected_at": d.detected_at.isoformat() if d.detected_at else None,
             "response_s": round((d.at - d.detected_at).total_seconds(), 1) if d.detected_at else None,
             "why": d.why, "effect": d.effect}
            for d in session.execute(select(Step6Decision).order_by(Step6Decision.at.desc(), Step6Decision.id.desc())
                                     .limit(limit)).scalars()]


@router.get("/ops/step6/why", responses=ERR)
def why(entity_id: str = Query(max_length=64), _: Principal = Depends(ops), session: Session = Depends(get_session)):
    """Why this decision? Every rain, shortage, closure, recovery and transfer decision about one thing."""
    rows = session.execute(select(Step6Decision).where(Step6Decision.entity_id == entity_id)
                           .order_by(Step6Decision.at)).scalars().all()
    return {"entity_id": entity_id, "decisions": [{"at": d.at.isoformat(), "kind": d.kind, "summary": d.summary,
                                                   "why": d.why, "effect": d.effect} for d in rows]}


@router.post("/ops/weather", responses=ERR)
def weather(body: WeatherIn, request: Request, p: Principal = Depends(ops), key: str = Depends(idempotency_key),
            ctx=Depends(get_ctx)):
    """A weather reading (live simulation / operations input). Rain Mode applies the level rules each minute."""
    def fn(s, c):
        w = rain_live.record_reading(s, c, body.mm, body.prob_heavy_30, source="ops")
        return {"id": w.id, "at": w.at.isoformat()}
    return run_command(request, ctx, p, key, body.model_dump(), fn)


@router.post("/ops/closures/{sid}/{action}", responses=ERR)
def closure_action(sid: str, action: str, request: Request, body: ClosureCheckIn | None = None,
                   p: Principal = Depends(ops), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    def fn(s, c):
        if action == "check":
            r = closures_live.operator_check(s, c, sid, bool(body and body.blocked), p.key)
        elif action == "clear-seen":
            r = closures_live.world_clear(s, c, sid, p.key)
        elif action == "reopen":
            r = closures_live.operator_reopen(s, c, sid, p.key)
        else:
            raise NotFound("Unknown closure action.")
        return {"section_id": r.section_id, "status": r.status}
    return run_command(request, ctx, p, key, {"sid": sid, "action": action, "blocked": bool(body and body.blocked)}, fn)


@router.post("/ops/orders/{order_id}/bag-decision", responses=ERR)
def bag(order_id: str, body: BagDecisionIn, request: Request, p: Principal = Depends(ops),
        key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return run_command(request, ctx, p, key, {"order_id": order_id, **body.model_dump()},
                       lambda s, c: recovery_live.bag_decision(s, c, order_id, body.action, body.customer_consent, p.key))


@router.post("/ops/judge/{kind}", responses=ERR)
def judge_button(kind: str, body: JudgeIn, request: Request, p: Principal = Depends(ops),
                 key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    """Judge test buttons: live simulation runs only, explicit confirmation, logged with simulated time."""
    return run_command(request, ctx, p, key, {"kind": kind, **body.model_dump()},
                       lambda s, c: judge.press(s, c, kind, body.params, body.confirm, p.key))


@router.post("/ops/transfers/{tid}/{action}", responses=ERR)
def ops_transfer(tid: int, action: str, request: Request, body: TransferActionIn | None = None,
                 p: Principal = Depends(ops), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    fns = {"approve": transfers_live.approve, "cancel": transfers_live.cancel}
    if action not in fns:
        raise NotFound("Operations may approve or cancel; the stores dispatch and receive.")
    v = body.version if body else None

    def fn(s, c):
        t = fns[action](s, c, tid, None, v, p.key)
        return {"id": t.id, "state": t.state, "version": t.version}
    return run_command(request, ctx, p, key, {"tid": tid, "action": action, "version": v}, fn)



# ----------------------------------------------------------------------------- Step 7: recorded replay (ops only)
@router.get("/ops/replay/pairs", responses=ERR)
def replay_pairs(_: Principal = Depends(ops)):
    """Saved benchmark run pairs (baseline vs final method) that share one tape checksum."""
    from app.services import replay
    return {"label": "recorded simulation replay", "pairs": replay.pairs()}


@router.get("/ops/replay", responses=ERR)
def replay_pair(a: str = Query(max_length=120), b: str = Query(max_length=120), _: Principal = Depends(ops),
                ctx=Depends(get_ctx)):
    from app.services import replay
    return replay.pair(a, b, ctx)
