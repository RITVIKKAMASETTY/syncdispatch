"""Step 5 live forecast + standby service (forecast worker). Same Forecaster and the same shared standby rule
(domain.standby) as the benchmark. Never blocks dispatch: it runs in its own process and only writes forecasts,
warnings and SUGGESTIONS (rider standby advice); a rider decides.

Each round (every 5 simulated minutes): attempts of the last hour (confirmed orders AND refused attempts) -> cell
forecast -> expected pickups per store -> need / gap -> standby suggestions for idle riders (Safety Guard checked,
break-due riders skipped, at most one change per rider per 5 minutes). Store rush warning when expected pickups exceed
what the pickers can pack; stock risk when expected SKU demand before restock exceeds unreserved stock minus a buffer.
Live simplification: there is no live rain forecast service, so the "rain forecast" input is the current condition.
Rounds are idempotent: one forecast per 5-minute bucket; one suggestion per (rider, forecast).
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import (Assignment, AuditLog, Forecast, Inventory, Order, OrderItem, Rider, StandbyAdvice,
                                    Store)
from app.adapters.routing.matrix import MatrixMiss
from app.domain import events as E
from app.domain import safety_guard
from app.domain.flow import BreakPolicy, break_due
from app.domain.safety_guard import TripPlan
from app.domain.standby import Counted, gaps, message, plan_moves
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, RiderStatus
from app.ml.demand import stock_alerts
from app.ml.runtime import LiveDay
from app.services.common import ledger_of
from app.services.travel import current_condition


def _secs(ctx, dt) -> float:
    loc = dt.astimezone(ZoneInfo(ctx.settings.timezone))
    return loc.hour * 3600 + loc.minute * 60 + loc.second + loc.microsecond / 1e6


def run_round(ctx, fc) -> dict:
    from app.services.faults import fail_if
    fail_if(ctx, "forecast")  # drill: the round fails; forecasts go stale and standby advice pauses after 10 min
    cfg = fc.cfg["standby"]
    now = ctx.clock.now()
    t = _secs(ctx, now)
    bucket = int(t // cfg["every_s"])
    with ctx.session_factory() as s, s.begin():
        last = s.execute(select(Forecast).order_by(Forecast.id.desc()).limit(1)).scalars().first()
        if last is not None and (last.payload or {}).get("bucket") == bucket and \
                (now - last.created_at).total_seconds() < 24 * 3600:
            return {"skipped": "already_forecast_this_bucket"}
        state = current_condition(s)
        since = now - timedelta(hours=1)
        day = LiveDay(SimpleNamespace(weather=[[0, state.condition]], seed=0, scenario="live"), fc.grid, fc.point_xy)
        pts = [(o.created_at, o.delivery_point_id) for o in s.execute(
            select(Order).where(Order.created_at >= since, Order.delivery_point_id.is_not(None))).scalars()]
        pts += [(a.at, a.entity_id) for a in s.execute(select(AuditLog).where(
            AuditLog.action == "order.refused", AuditLog.at >= since)).scalars()]
        for at, pid in sorted(pts):
            if pid in fc.point_xy:
                day.add(pid, _secs(ctx, at))
        exp = fc.store_pickups(day, t)
        stores = list(s.execute(select(Store).order_by(Store.id)).scalars())
        opt = cfg["orders_per_trip_heavy"] if state.condition == "HEAVY" else cfg["orders_per_trip"]
        counted, free = [], []
        active = {a.rider_id for a in s.execute(select(Assignment).where(
            Assignment.status.in_([x.value for x in ACTIVE_ASSIGNMENT_STATUSES]))).scalars()}
        recent = {a.rider_id for a in s.execute(select(StandbyAdvice).where(
            StandbyAdvice.created_at >= now - timedelta(seconds=cfg["hold_advice_s"]))).scalars()}
        riders = {r.id: r for r in s.execute(select(Rider).where(Rider.status != RiderStatus.OFF_DUTY.value)).scalars()
                  if r.stopped_at is None and (r.paused_until is None or r.paused_until <= now)}
        if ctx.settings.ruleset == "v2":
            from app.services.rain_live import new_trips_allowed
            if not new_trips_allowed(s):
                riders = {}  # Step 6: no standby moves in severe rain (the forecast is still recorded)
        store_ids = {st.id for st in stores}
        for r in riders.values():
            if r.status == RiderStatus.IDLE.value and r.point_id in store_ids:
                counted.append(Counted(r.id, r.point_id, 0.0))
                if r.id not in active and r.id not in recent:
                    free.append((r.id, r.point_id))
            elif r.status == RiderStatus.RETURNING.value and r.return_store_id and r.return_eta_at:
                left = max(0.0, (r.return_eta_at - now).total_seconds())
                if left <= cfg["window_s"]:
                    counted.append(Counted(r.id, r.return_store_id, left))
        gap = gaps({st.id: exp.get(st.id, 0.0) for st in stores}, counted, opt, cfg["window_s"], cfg["slice_s"])
        prof = ctx.planner.profile(state)
        cap = ctx.rules.rule(state.condition).planning_speed_cap_kmh

        def travel(a, b):
            try:
                leg = ctx.routing.matrix.pair(prof, a, b) if ctx.routing.matrix is not None else None
            except MatrixMiss:
                leg = None
            if leg is None:
                return None
            if ctx.settings.ruleset == "v2":
                from app.services.closures_live import allowed
                if not allowed(ctx, a, b, leg[1]):
                    return None  # Step 6: never advise a move over a closed road
            return (max(ctx.planner.planned(leg[0], state, now), leg[1] / 1000 / (cap + 0.049) * 3600), leg[1])

        def safe(rid, st, secs, metres):
            r = riders[rid]
            led = ledger_of(r)
            if r.planned_break_after_s is not None and break_due(BreakPolicy(), ctx.limits, led, now,
                                                                  r.planned_break_after_s, r.shift_end_at):
                return False
            plan = TripPlan(distance_km=metres / 1000, to_store_s=secs, wait_at_store_s=0.0, to_customer_s=0.0,
                            handover_s=0.0, orders=0, speed_cap_kmh=cap)
            return safety_guard.check(ctx.limits, led, plan, now, phase="offer", available_until=r.shift_end_at).allowed
        moves = plan_moves(free, gap, travel, cfg, safe)
        capacity = {st.id: ctx.settings.store_pickers_default * 900 / (ctx.settings.eta_pick_minutes * 60) for st in stores}
        payload = {"bucket": bucket, "t": t, "source": fc.source, "condition": state.condition,
                   "stores": {st.id: {"expected_pickups_15min": round(exp.get(st.id, 0.0), 2),
                                      "need": max(0, gap.get(st.id, 0) + sum(1 for c in counted if c.store == st.id)),
                                      "counted_riders": sum(1 for c in counted if c.store == st.id),
                                      "gap": gap.get(st.id, 0), "pack_capacity_15min": round(capacity[st.id], 1),
                                      "rush_warning": exp.get(st.id, 0.0) > capacity[st.id],
                                      "stock_risk": _stock_risk(s, st.id, exp.get(st.id, 0.0), now)} for st in stores},
                   "top_cells": sorted(({"cell": c, "expected": round(v, 2)} for c, v in fc.predict_cells(day, t).items()),
                                       key=lambda x: -x["expected"])[:10],
                   "advice": [{"rider": m.rider_id, "store": m.store, "travel_s": round(m.travel_s), "net_benefit_s": round(m.net_benefit_s)}
                              for m in moves]}
        f = Forecast(created_at=now, model=fc.source[:40], payload=payload)
        s.add(f)
        s.flush()
        for st in stores:
            emit(s, ctx, E.FORECAST, "ForecastUpdated", entity_type="forecast", entity_id=f.id, version=1,
                 payload={"store_id": st.id, **payload["stores"][st.id]}, store_id=st.id)
        names = {st.id: st.name for st in stores}
        for m in moves:
            for old in s.execute(select(StandbyAdvice).where(StandbyAdvice.rider_id == m.rider_id,
                                                             StandbyAdvice.status == "SUGGESTED")).scalars():
                old.status, old.decided_at, old.version = "REPLACED", now, old.version + 1
            a = StandbyAdvice(id=uuid.uuid4(), rider_id=m.rider_id, store_id=m.store, status="SUGGESTED",
                              travel_s=m.travel_s, distance_m=m.distance_m, message=message(names[m.store], m.travel_s),
                              reason={"expected_pickups_15min": payload["stores"][m.store]["expected_pickups_15min"],
                                      "gap": payload["stores"][m.store]["gap"], "net_benefit_s": round(m.net_benefit_s),
                                      "model": fc.source}, forecast_id=f.id, created_at=now)
            s.add(a)
            s.flush()
            emit(s, ctx, E.POSITIONING, "StandbySuggested", entity_type="standby_advice", entity_id=a.id, version=1,
                 payload={"store_id": m.store, "message": a.message}, rider_id=m.rider_id)
        return {"forecast_id": f.id, "advice": len(moves), "source": fc.source}


def _stock_risk(s, store_id: str, expected_orders: float, now) -> list[dict]:
    since = now - timedelta(hours=2)
    rows = s.execute(select(OrderItem.sku, func.count(), func.avg(OrderItem.qty)).join(Order, Order.id == OrderItem.order_id)
                     .where(Order.store_id == store_id, Order.created_at >= since).group_by(OrderItem.sku)).all()
    n = s.execute(select(func.count()).select_from(Order).where(Order.store_id == store_id, Order.created_at >= since)).scalar()
    if not n:
        return []
    share = {sku: c / n for sku, c, _ in rows}
    upo = {sku: float(q) for sku, _, q in rows}
    unres = {i.sku: i.on_hand - i.reserved for i in s.execute(select(Inventory).where(
        Inventory.store_id == store_id, Inventory.sku.in_(list(share)))).scalars()}
    return stock_alerts(expected_orders * 2, share, upo, unres)[:10]  # next 30 min (2 x 15-minute forecasts)


def latest(s, max_age_s: float, now) -> Forecast | None:
    """The newest forecast, or None when it is older than the staleness limit (standby advice pauses)."""
    f = s.execute(select(Forecast).order_by(Forecast.id.desc()).limit(1)).scalars().first()
    if f is None or (now - f.created_at).total_seconds() > max_age_s:
        return None
    return f
