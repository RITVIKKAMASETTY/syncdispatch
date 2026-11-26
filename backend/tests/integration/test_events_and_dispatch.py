"""Events, idempotent consumers, dead letters and dispatch (tests 4, 5, 6, 7)."""
from __future__ import annotations

import threading
import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import Alert, Assignment, DeadLetter, Order, PickingTask, ProcessedEvent, Rider
from app.domain import events as E
from app.domain.errors import SafetyBlocked
from app.ports import EventEnvelope, StreamMessage
from app.services import dispatch, maintenance, rider_ops
from app.workers.store_worker import make_worker as make_store
from tests.conftest import common_sku, set_stock
from tests.helpers import Pipeline, on_duty, place

import pytest


def _stocked(sf, qty=50):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, qty)
    return sku


def _picking_events(mem_bus):
    return [(mid, ev) for mid, ev in mem_bus._streams[E.PICKING]]


def test_4_same_event_delivered_twice_has_one_effect(sf, ctx, mem_bus):
    sku = _stocked(sf)
    oid, _ = place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, mem_bus)
    p.relay.run_once()
    (mid, ev), = _picking_events(mem_bus)
    w = make_store(ctx, mem_bus)
    assert w.process(StreamMessage(E.PICKING, mid, ev, 1)) == "created"
    assert w.process(StreamMessage(E.PICKING, mid, ev, 2)) == "duplicate"
    # same business task, NEW event id (e.g. republished after Redis data loss)
    ev2 = EventEnvelope.from_dict({**ev.to_dict(), "event_id": str(uuid.uuid4())})
    assert w.process(StreamMessage(E.PICKING, "99-0", ev2, 1)) == "exists"
    with sf() as s:
        assert s.execute(select(func.count()).select_from(PickingTask)).scalar() == 1
        assert s.execute(select(func.count()).select_from(ProcessedEvent)).scalar() == 2


def test_relay_publishing_twice_is_harmless(sf, ctx, mem_bus):
    sku = _stocked(sf)
    place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, mem_bus)
    p.relay.run_once()
    # simulate crash after XADD but before marking published: publish every row again
    from app.adapters.db.models import Outbox
    with sf() as s:
        for row in s.execute(select(Outbox)).scalars():
            mem_bus.publish(row.stream, EventEnvelope.from_dict(row.event))
    p.drain()
    with sf() as s:
        assert s.execute(select(func.count()).select_from(PickingTask)).scalar() == 1


def test_early_event_is_deferred_then_dead_lettered_after_5(sf, ctx, mem_bus):
    ev = EventEnvelope(str(uuid.uuid4()), "PickingTaskRequested", "order", str(uuid.uuid4()), 1, "t", "t", "test",
                       "trace", {}, order_id=None)
    mid = mem_bus.publish(E.PICKING, ev)
    w = make_store(ctx, mem_bus)
    ctx.settings = ctx.settings.model_copy(update={"claim_idle_ms": 0})
    w.ctx = ctx
    w.ensure_groups()
    w.claim_every_s = 0
    results = []
    for _ in range(8):
        for m in mem_bus.read_group([E.PICKING], w.group, "c", 10, 0):
            results.append(w.process(m))
        for m in mem_bus.claim_idle(E.PICKING, w.group, "c", 0, 10):
            results.append(w.process(m))
    assert results[:5] == ["deferred"] * 5
    assert "dead_lettered" in results
    assert mem_bus.pending_count(E.PICKING, w.group) == 0
    # a duplicate dead letter is harmless
    w.dead_letter(StreamMessage(E.PICKING, mid, ev, 6), "again")
    with sf() as s:
        assert s.execute(select(func.count()).select_from(DeadLetter)).scalar() == 1
        assert s.execute(select(func.count()).select_from(Alert).where(Alert.kind == "dead_letter")).scalar() == 1
    assert len(mem_bus.dlq[E.dlq(E.PICKING)]) == 1


def test_5_parallel_dispatch_never_double_books(sf, ctx):
    sku = _stocked(sf)
    on_duty(sf, ctx, "R01", "R02")
    orders = [place(sf, ctx, customer=f"C{i:02d}", items={sku: 1})[0] for i in range(1, 7)]
    barrier = threading.Barrier(len(orders) * 2)
    errors = []

    def run(oid):
        barrier.wait()
        for _ in range(5):
            try:
                with sf() as s, s.begin():
                    dispatch.dispatch_order(s, ctx, oid)
                return
            except Exception as e:  # IntegrityError from the partial unique index -> retry like the worker
                errors.append(type(e).__name__)
    ts = [threading.Thread(target=run, args=(o,)) for o in orders for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with sf() as s:
        active = s.execute(select(Assignment).where(Assignment.status == "OFFERED")).scalars().all()
        assert len(active) == 2
        assert len({a.rider_id for a in active}) == 2
        assert len({a.order_id for a in active}) == 2
        assert s.execute(select(func.count()).select_from(Rider).where(Rider.status == "BUSY")).scalar() == 2
        waiting = s.execute(select(func.count()).select_from(Order).where(Order.dispatch_waiting_since.is_not(None))).scalar()
        assert waiting == 4


def test_6_no_rider_means_waiting_then_assigned_when_available(sf, ctx, mem_bus):
    sku = _stocked(sf)
    oid, _ = place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, mem_bus)
    p.drain()
    with sf() as s:
        o = s.get(Order, oid)
        assert o.dispatch_wait_reason == "NO_IDLE_RIDER" and o.dispatch_waiting_since is not None
    assert mem_bus.pending_count(E.DISPATCH, E.DISPATCH_GROUP) == 0  # acked, not a failure
    assert not mem_bus.dlq
    on_duty(sf, ctx, "R05")  # publishes dispatch requests for waiting orders
    p.drain()
    with sf() as s:
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
        assert a.rider_id == "R05" and a.status == "OFFERED"
        assert s.get(Order, oid).dispatch_waiting_since is None


def test_longest_idle_decline_not_reoffered_and_expiry(sf, ctx, clock, mem_bus):
    sku = _stocked(sf)
    on_duty(sf, ctx, "R03")
    clock.advance(60)
    on_duty(sf, ctx, "R04")
    oid, _ = place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, mem_bus)
    p.drain()
    with sf() as s:
        a1 = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
        idle_before = s.get(Rider, "R03").idle_since
    assert a1.rider_id == "R03"  # longest idle
    with sf() as s, s.begin():
        rider_ops.decline(s, ctx, "R03", a1.id)
    p.drain()
    with sf() as s:
        a2 = s.execute(select(Assignment).where(Assignment.order_id == oid, Assignment.status == "OFFERED")).scalars().one()
        assert a2.rider_id == "R04"
        assert s.get(Rider, "R03").idle_since == idle_before  # no penalty: idle time kept
    clock.advance(ctx.settings.offer_timeout_seconds + 1)
    assert maintenance.expire_offers(ctx) == 1
    p.drain()
    with sf() as s:
        assert s.get(Assignment, a2.id).status == "EXPIRED"
        o = s.get(Order, oid)
        assert o.dispatch_wait_reason == "ONLY_DECLINED_RIDERS_IDLE"  # not re-offered to R03/R04
        assert s.get(Rider, "R04").status == "IDLE"


def test_7_break_and_shift_rules_block_unsafe_offers(sf, ctx, clock, mem_bus):
    sku = _stocked(sf)
    on_duty(sf, ctx, "R01")
    clock.advance(hours=3, minutes=55)  # IDLE time is work time
    oid, _ = place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, mem_bus)
    p.drain()
    with sf() as s:
        o = s.get(Order, oid)
        assert o.dispatch_wait_reason == "ALL_RIDERS_BLOCKED_BY_SAFETY"
        assert s.execute(select(func.count()).select_from(Assignment)).scalar() == 0
    clock.advance(minutes=6)  # now past 4 h of continuous work: the break is required
    # required break cannot end early
    with sf() as s, s.begin():
        rider_ops.start_break(s, ctx, "R01")
    with sf() as s, s.begin():
        with pytest.raises(SafetyBlocked):
            rider_ops.end_break(s, ctx, "R01")
    # going off and on duty does not reset limits
    with sf() as s, s.begin():
        rider_ops.go_off_duty(s, ctx, "R01")
    with sf() as s, s.begin():
        rider_ops.go_on_duty(s, ctx, "R01")
    p.drain()
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Assignment)).scalar() == 0
    # a full 30-minute break resets continuous work -> assigned
    with sf() as s, s.begin():
        rider_ops.start_break(s, ctx, "R01")
    clock.advance(minutes=30)
    assert maintenance.end_breaks(ctx) == 1  # scheduler ends the break
    p.drain()
    with sf() as s:
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
        assert a.rider_id == "R01"


def test_7_shift_limit_blocks_and_new_day_resets(sf, ctx, clock):
    with sf() as s, s.begin():
        r = s.get(Rider, "R02")
        r.shift_date = clock.now().date()
        r.shift_seconds = 9 * 3600
    with pytest.raises(SafetyBlocked), sf() as s, s.begin():
        rider_ops.go_on_duty(s, ctx, "R02")
    clock.advance(days=1)
    with sf() as s, s.begin():
        rider_ops.go_on_duty(s, ctx, "R02")


def test_safety_rechecked_on_accept(sf, ctx, clock, mem_bus):
    ctx.settings = ctx.settings.model_copy(update={"offer_timeout_seconds": 7200})
    sku = _stocked(sf)
    on_duty(sf, ctx, "R01")
    clock.advance(hours=3)
    oid, _ = place(sf, ctx, items={sku: 1})
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
    # rider waits; accepting now would cross 4 h with the cautious trip time
    clock.advance(seconds=3600 - a.plan_cautious_s + 60)
    with sf() as s, s.begin():
        res = rider_ops.accept(s, ctx, "R01", a.id)
    assert not res.accepted and "would_exceed_continuous_work" in res.reasons
    with sf() as s:
        assert s.get(Assignment, a.id).status == "CANCELLED"
        assert s.get(Rider, "R01").status == "IDLE"


def test_active_trip_violation_alerts_ops(sf, ctx, clock, mem_bus):
    sku = _stocked(sf)
    on_duty(sf, ctx, "R01")
    clock.advance(hours=3)
    oid, _ = place(sf, ctx, items={sku: 1})
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
    with sf() as s, s.begin():
        assert rider_ops.accept(s, ctx, "R01", a.id).accepted
    clock.advance(minutes=61)  # trip takes much longer than planned
    assert maintenance.check_active_trip_safety(ctx) == 1
    assert maintenance.check_active_trip_safety(ctx) == 0  # recorded once
    with sf() as s:
        al = s.execute(select(Alert).where(Alert.kind == "safety_violation")).scalars().one()
        assert al.rider_id == "R01" and "speed up" in al.message


def test_scheduler_republishes_stalled_work(sf, ctx, clock, mem_bus):
    sku = _stocked(sf)
    oid, _ = place(sf, ctx, items={sku: 1})
    from app.adapters.db.models import Outbox
    with sf() as s, s.begin():  # pretend Redis lost every message
        for row in s.execute(select(Outbox)).scalars():
            row.published_at = clock.now()
    clock.advance(31)
    out = maintenance.find_stalled(ctx)
    assert out == {"picking": 1, "dispatch": 1}
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        assert s.execute(select(func.count()).select_from(PickingTask)).scalar() == 1
