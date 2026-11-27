"""Scheduler use cases: offer expiry, break ends, retries, stalled work, safety and lateness checks.

Each function runs its own short transactions and is safe to run repeatedly.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert

from app.adapters.bus.outbox import emit
from app.adapters.clock import speed_of, wall_now
from app.adapters.db.models import Assignment, Order, Outbox, PickingTask, ProcessHeartbeat, Rider, SafetyViolation
from app.domain import events as E
from app.domain import safety_guard
from app.domain.errors import DomainError
from app.domain.states import (
    ACCEPTED_TRIP_STATUSES,
    ACTIVE_ASSIGNMENT_STATUSES,
    DISPATCHABLE_ORDER_STATUSES,
    OPEN_ORDER_STATUSES,
    AssignmentStatus,
    OrderStatus,
    RiderStatus,
)
from app.logging import get_logger
from app.services import rider_ops
from app.services.common import active_assignment, bump, emit_order, ledger_of, raise_alert, refresh_eta, request_dispatch

log = get_logger("scheduler")


def _each(ctx, ids, fn) -> int:
    n = 0
    for i in ids:
        try:
            with ctx.session_factory() as s, s.begin():
                if fn(s, i):
                    n += 1
        except DomainError as e:
            log.info("maintenance_skip", id=str(i), reason=e.message)
    return n


def expire_offers(ctx) -> int:
    with ctx.session_factory() as s:
        ids = s.execute(select(Assignment.id).where(
            Assignment.status == AssignmentStatus.OFFERED.value, Assignment.expires_at <= ctx.clock.now()
        )).scalars().all()
    return _each(ctx, ids, lambda s, i: rider_ops.expire_offer(s, ctx, i))


def end_breaks(ctx) -> int:
    cutoff = ctx.clock.now() - timedelta(seconds=ctx.limits.required_break_s)
    with ctx.session_factory() as s:
        ids = s.execute(select(Rider.id).where(
            Rider.status == RiderStatus.ON_BREAK.value, Rider.segment_started_at <= cutoff
        )).scalars().all()

    def _end(s, rid):
        rider_ops.end_break(s, ctx, rid, by="scheduler")
        return True
    return _each(ctx, ids, _end)


def retry_waiting(ctx, min_gap_s: float = 15.0) -> int:
    """Backup for 'publish when a rider becomes available'."""
    cutoff = ctx.clock.now() - timedelta(seconds=min_gap_s)
    with ctx.session_factory() as s, s.begin():
        orders = s.execute(select(Order).where(
            Order.dispatch_waiting_since.is_not(None),
            Order.status.in_([x.value for x in DISPATCHABLE_ORDER_STATUSES]),
            (Order.dispatch_requested_at.is_(None)) | (Order.dispatch_requested_at <= cutoff),
        ).order_by(Order.dispatch_waiting_since).limit(50).with_for_update(skip_locked=True)).scalars().all()
        for o in orders:
            request_dispatch(s, ctx, o, "scheduler_retry_waiting")
        return len(orders)


def find_stalled(ctx, stall_s: float | None = None) -> dict:
    """Lost Redis data safety net: re-publish the next task for orders that made no progress."""
    stall_s = stall_s if stall_s is not None else ctx.settings.stall_check_seconds * speed_of(ctx.clock)
    now = ctx.clock.now()
    cutoff = now - timedelta(seconds=stall_s)
    out = {"picking": 0, "dispatch": 0}
    with ctx.session_factory() as s, s.begin():
        no_task = s.execute(select(Order).where(
            Order.status == OrderStatus.CONFIRMED.value, Order.created_at <= cutoff,
            ~exists().where(PickingTask.order_id == Order.id),
        ).limit(100).with_for_update(skip_locked=True)).scalars().all()
        for o in no_task:
            emit(s, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=o.id, version=o.version,
                 payload={"reason": "scheduler_stalled"}, order_id=o.id, store_id=o.store_id,
                 customer_id=o.customer_id)
            out["picking"] += 1
        active = select(Assignment.id).where(
            Assignment.order_id == Order.id,
            Assignment.status.in_([x.value for x in ACTIVE_ASSIGNMENT_STATUSES]))
        no_rider = s.execute(select(Order).where(
            Order.status.in_([x.value for x in DISPATCHABLE_ORDER_STATUSES]),
            Order.dispatch_waiting_since.is_(None),
            Order.created_at <= cutoff,
            (Order.dispatch_requested_at.is_(None)) | (Order.dispatch_requested_at <= cutoff),
            ~exists(active),
        ).limit(100).with_for_update(skip_locked=True)).scalars().all()
        for o in no_rider:
            request_dispatch(s, ctx, o, "scheduler_stalled")
            out["dispatch"] += 1
        stuck = s.execute(select(func.count()).select_from(Outbox).where(
            Outbox.published_at.is_(None),
            Outbox.created_at <= now - timedelta(seconds=60 * speed_of(ctx.clock)))).scalar()
        if stuck:
            raise_alert(s, ctx, "outbox_stalled", f"{stuck} events waiting more than 60 s to be published "
                        "(is outbox-relay or Redis down?).", severity="critical",
                        dedupe_key=f"outbox_stalled:{now:%Y%m%d%H%M}")
    return out


def check_active_trip_safety(ctx) -> int:
    """Real elapsed time can push an active trip over a limit: alert ops and record it."""
    now = ctx.clock.now()
    n = 0
    with ctx.session_factory() as s, s.begin():
        rows = s.execute(select(Assignment, Rider).join(Rider, Rider.id == Assignment.rider_id).where(
            Assignment.status.in_([x.value for x in ACCEPTED_TRIP_STATUSES]))).all()
        for a, r in rows:
            for kind in safety_guard.active_trip_violations(ctx.limits, ledger_of(r), now):
                new = s.execute(insert(SafetyViolation).values(
                    rider_id=r.id, assignment_id=a.id, kind=kind, created_at=now,
                    detail={"work_s": ledger_of(r).current_work_seconds(now),
                            "shift_s": ledger_of(r).current_shift_seconds(now)},
                ).on_conflict_do_nothing().returning(SafetyViolation.id)).scalar()
                if new:
                    n += 1
                    raise_alert(s, ctx, "safety_violation",
                                f"Rider {r.name}: active trip crossed limit ({kind.replace('_', ' ')}). "
                                "Do not ask the rider to speed up; plan a break after this trip.",
                                severity="critical", entity_type="assignment", entity_id=a.id, rider_id=r.id,
                                dedupe_key=f"safety:{a.id}:{kind}")
    return n


def notify_late(ctx) -> int:
    """Late orders update the customer (no rider countdown, no penalty)."""
    now = ctx.clock.now()
    n = 0
    with ctx.session_factory() as s, s.begin():
        orders = s.execute(select(Order).where(
            Order.status.in_([x.value for x in OPEN_ORDER_STATUSES]), Order.late_notified_at.is_(None),
            Order.first_eta_at.is_not(None), Order.first_eta_at < now,
        ).limit(100).with_for_update(skip_locked=True)).scalars().all()
        for o in orders:
            o.late_notified_at = now
            refresh_eta(s, ctx, o, active_assignment(s, o.id))
            bump(o, ctx)
            emit_order(s, ctx, o, "OrderRunningLate", {"first_eta_at": o.first_eta_at.isoformat()})
            n += 1
    return n


def check_heartbeats(ctx) -> int:
    now = wall_now()  # heartbeats are written in real time (infrastructure), also in live replay
    stale = now - timedelta(seconds=ctx.settings.heartbeat_stale_seconds)
    n = 0
    with ctx.session_factory() as s, s.begin():
        for hb in s.execute(select(ProcessHeartbeat).where(ProcessHeartbeat.last_beat_at < stale,
                                                           ProcessHeartbeat.last_beat_at > now - timedelta(minutes=10))).scalars():
            if raise_alert(s, ctx, "process_stale", f"Process {hb.name} (pid {hb.pid}) stopped sending heartbeats.",
                           severity="warning", dedupe_key=f"stale:{hb.process_id}:{hb.last_beat_at:%H%M}"):
                n += 1
    return n
