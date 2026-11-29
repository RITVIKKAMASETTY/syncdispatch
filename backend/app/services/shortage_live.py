"""Step 6 live Rider Shortage Mode (shared rule: domain.shortage). Run by the conditions worker every simulated minute.

Inputs come from the same snapshot as the live capacity rule (capacity_live.decide_for_ex): safe available
rider-seconds in the next 30 minutes (stopped and paused riders excluded), committed work, and whether a typical new
order could be served within the 30-minute capacity ETA from each store. `planned` = the roster plan for the same
window (scheduled shifts minus planned breaks, before absences, stops and pauses).
Actions: WATCH warns managers and suggests reviewing breaks (never changes them) and reserve riders; SHORTAGE re-plans
waiting work and tightens intake; CRITICAL pauses affected immediate orders (later slots offered) and alerts the
operator. A shortage never changes breaks, the number of orders per trip or the batch delay.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Order, Rider, ShortageState, Store
from app.domain import capacity as cap
from app.domain import events as E
from app.domain import shortage as SH
from app.domain.states import OrderStatus
from app.services.capacity_live import decide_for_ex, rules_from_settings
from app.services.common import raise_alert, request_dispatch_for_waiting
from app.services.step6_common import decision, shortage_rules
from app.services.travel import current_condition


def load(session, *, lock: bool = False) -> ShortageState:
    row = session.get(ShortageState, 1, with_for_update=lock)
    if row is None:
        row = ShortageState(id=1, level="NORMAL", version=1, reasons=[], critical_stores=[])
        session.add(row)
        session.flush()
    return row


def current(session) -> ShortageState:
    return session.get(ShortageState, 1) or ShortageState(id=1, level="NORMAL", version=0, reasons=[], critical_stores=[])


def planned_seconds(session, ctx, now, window_s: float) -> float:
    shifts, brk = [], {}
    for r in session.execute(select(Rider)).scalars():
        if r.shift_start_at is None or r.shift_end_at is None:
            continue
        s0 = (r.shift_start_at - now).total_seconds()
        s1 = (r.shift_end_at - now).total_seconds()
        shifts.append((r.id, s0, s1))
        if r.planned_break_after_s is not None:
            brk[r.id] = s0 + r.planned_break_after_s
    return SH.planned_rider_seconds(shifts, 0.0, window_s, ctx.limits.required_break_s, brk.get)


def run_round(ctx) -> dict:
    rules = shortage_rules()
    with ctx.session_factory() as s, s.begin():
        row = load(s, lock=True)
        now = ctx.clock.now()
        state = current_condition(s)
        stores = [x for x in s.execute(select(Store.id).order_by(Store.id)).scalars()]
        crit, safe, load_v = [], 0.0, None
        w = rules_from_settings(ctx.settings).window_s
        ok_any = False
        for st in stores:
            res, windows, committed, _, queued, travel = decide_for_ex(s, ctx, None, st, state)
            safe = cap.available_seconds(windows, w)
            load_v = None if safe <= 0 else committed / safe
            ok = res.feasible_rider is not None and res.quoted_eta_s is not None and res.quoted_eta_s <= 1800
            ok_any = ok_any or ok
            if not ok:
                crit.append(st)
        packed = s.execute(select(Order).where(Order.status == OrderStatus.PACKED.value,
                                               Order.rider_assigned_at.is_(None))).scalars().all()
        oldest = max(((now - o.packed_at).total_seconds() for o in packed if o.packed_at), default=0.0)
        planned = planned_seconds(s, ctx, now, w)
        t = (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()
        old = SH.ShortageState(row.level, 0.0, None if row.clear_since_at is None else
                               t - (now - row.clear_since_at).total_seconds(), row.version, tuple(row.reasons or ()), row.ratio)
        new = SH.step(rules, old, t, SH.ShortageInputs(safe, planned, load_v, oldest, ok_any))
        row.ratio, row.load, row.critical_stores, row.updated_at = new.ratio, load_v, crit, now
        row.clear_since_at = None if new.clear_since_t is None else now - timedelta(seconds=t - new.clear_since_t)
        out = {"level": new.level, "ratio": new.ratio, "load": load_v, "critical_stores": crit}
        if new.level != row.level:
            frm = row.level
            row.level, row.since_at, row.version, row.reasons = new.level, now, row.version + 1, list(new.reasons)
            emit(s, ctx, E.WORLD, "ShortageLevelChanged", entity_type="shortage_state", entity_id="1", version=row.version,
                 payload={"level": new.level, "from": frm, "reasons": list(new.reasons), "critical_stores": crit})
            actions = {"WATCH": "warn managers; review coming breaks (never changed); request reserve riders if any",
                       "SHORTAGE": "re-plan uncommitted work; use arrived reserves; limit intake",
                       "CRITICAL": "pause affected immediate orders; offer unconfirmed later slots; operator alerted",
                       "NORMAL": "normal operation"}[new.level]
            raise_alert(s, ctx, "rider_shortage", f"Rider shortage {frm} -> {new.level}: {actions}",
                        severity="critical" if new.level in ("SHORTAGE", "CRITICAL") else "warning",
                        dedupe_key=f"shortage:{row.version}")
            decision(s, ctx, "shortage", f"Shortage level {frm} -> {new.level}",
                     {"reasons": list(new.reasons), "safe_rider_min": round(safe / 60, 1), "planned_rider_min": round(planned / 60, 1),
                      "load": None if load_v is None else round(load_v, 3), "oldest_packed_wait_s": round(oldest)},
                     entity_type="shortage_state", entity_id=1, effect={"actions": actions, "critical_stores": crit})
            if SH.RANK[new.level] >= SH.RANK["SHORTAGE"]:
                request_dispatch_for_waiting(s, ctx, "shortage_replan", limit=50)
            out["changed"] = f"{frm}->{new.level}"
        return out
