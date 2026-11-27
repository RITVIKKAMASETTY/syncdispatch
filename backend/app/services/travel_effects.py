"""What happens when the travel condition changes (consumer of world.events, TravelConditionChanged).

* Every open order gets a new ETA computed from its stored BASE road values with the new condition.
* Every ACCEPTED active trip is re-planned for the time it still needs; if finishing it cautiously would now
  cross the continuous-work or shift limit, operations is alerted (riders are never asked to speed up).
* Offers not yet accepted are re-checked by the Safety Guard on acceptance with the new condition.
Pure re-planning: no network call (base values for dry AND rain were stored when the order/offer was made).
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Order, Rider
from app.domain.states import ACCEPTED_TRIP_STATUSES, OPEN_ORDER_STATUSES, AssignmentStatus
from app.services.common import (
    active_assignment,
    base_to_customer,
    base_to_store,
    bump,
    emit_order,
    ledger_of,
    pick_remaining_s,
    raise_alert,
    refresh_eta,
)
from app.services.travel import ConditionState, current_condition


def remaining_trip_s(ctx, o: Order, a: Assignment, state: ConditionState, now) -> float | None:
    """Planned time still needed to finish this trip under `state`, from saved points and elapsed time
    (no live position). None = data missing. With return-to-store (Step 3) the ride back is part of the trip."""
    core = _remaining_to_handover_s(ctx, o, a, state, now)
    if core is None or not ctx.settings.rider_return_to_store:
        return core
    leg = ((a.routing_info or {}).get("return_legs") or {}).get(ctx.planner.profile(state))
    if not leg:
        return core
    return core + ctx.planner.planned(leg[0], state, now + timedelta(seconds=core))


def _remaining_to_handover_s(ctx, o: Order, a: Assignment, state: ConditionState, now) -> float | None:
    pl = ctx.planner
    profile = pl.profile(state)
    b_cust = base_to_customer(o, profile)
    if b_cust is None:
        return None
    handover = pl.handover_s(state)
    if a.status == AssignmentStatus.COLLECTED:
        to_cust = pl.planned(b_cust, state, a.collected_at)
        return max(0.0, (a.collected_at + timedelta(seconds=to_cust) - now).total_seconds()) + handover
    pick = pick_remaining_s(ctx, o, now)
    if a.status == AssignmentStatus.AT_STORE:
        return pick + pl.planned(b_cust, state, now + timedelta(seconds=pick)) + handover
    b_store = base_to_store(a, profile)
    if b_store is None or a.accepted_at is None:
        return None
    to_store_left = max(0.0, pl.planned(b_store, state, a.accepted_at) - (now - a.accepted_at).total_seconds())
    lead = max(to_store_left, pick)  # overlapping rider travel and picking counted once
    return lead + pl.planned(b_cust, state, now + timedelta(seconds=lead)) + handover


def apply_condition_change(session: Session, ctx, ev) -> str:
    state = current_condition(session)
    if state.version < int(ev.version):
        return "stale_event"  # an older committed state cannot be applied from a newer event
    if state.version > int(ev.version):
        return "superseded"  # a newer change already arrived; its own event will update everything
    now = ctx.clock.now()
    orders = session.execute(select(Order).where(Order.status.in_([s.value for s in OPEN_ORDER_STATUSES]))
                             .order_by(Order.created_at).with_for_update()).scalars().all()
    updated = alerted = 0
    for o in orders:
        a = active_assignment(session, o.id)
        before = (o.eta_at, o.eta_label)
        refresh_eta(session, ctx, o, a, state=state)
        if (o.eta_at, o.eta_label) != before:
            bump(o, ctx)
            emit_order(session, ctx, o, "OrderEtaUpdated", {"condition": state.condition,
                                                            "condition_version": state.version})
            updated += 1
        if a is None or a.status not in ACCEPTED_TRIP_STATUSES:
            continue
        r = session.get(Rider, a.rider_id)
        remaining = remaining_trip_s(ctx, o, a, state, now)
        if remaining is None:
            raise_alert(session, ctx, "active_trip_replan_missing_data",
                        f"Rider {r.name}: cannot re-plan active trip under {state.condition} (road data missing).",
                        severity="warning", entity_type="assignment", entity_id=a.id, rider_id=r.id,
                        dedupe_key=f"replan_missing:{a.id}:{state.version}")
            continue
        cautious = remaining * ctx.limits.caution_factor
        led = ledger_of(r)
        crosses = []
        if led.current_work_seconds(now) + cautious > ctx.limits.max_continuous_work_s:
            crosses.append("continuous work")
        if led.current_shift_seconds(now) + cautious > ctx.limits.max_shift_s:
            crosses.append("shift")
        if crosses:
            alerted += 1
            raise_alert(session, ctx, "active_trip_condition_risk",
                        f"Rider {r.name}: under {state.condition} the active trip may cross the {' and '.join(crosses)} "
                        f"limit (cautious {cautious / 60:.0f} min left). Plan a break after this trip; "
                        "never ask the rider to speed up.",
                        severity="critical", entity_type="assignment", entity_id=a.id, rider_id=r.id,
                        dedupe_key=f"condition_risk:{a.id}:{state.version}")
    return f"etas_updated={updated} trips_alerted={alerted}"
