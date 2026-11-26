"""Checkout, stock reservation, cancellation and collection rules (tests 1, 2, 8, 9)."""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select

from app.adapters.db.models import Assignment, Order, Outbox, PickingTask, Reservation, Rider
from app.domain.errors import Conflict, ValidationFailed
from app.services import cancellation, rider_ops, store_ops
from tests.conftest import common_sku, set_stock, stock
from tests.helpers import Pipeline, on_duty, place


def test_1_two_checkouts_compete_for_last_item(sf, ctx):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, 0)
    set_stock(sf, "S2", sku, 1)
    barrier = threading.Barrier(2)
    results = []

    def buy(cust):
        barrier.wait()
        try:
            results.append(("ok", place(sf, ctx, customer=cust, items={sku: 1})))
        except Conflict as e:
            results.append(("conflict", e.code))
    ts = [threading.Thread(target=buy, args=(c,)) for c in ("C01", "C02")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r[0] for r in results) == ["conflict", "ok"]
    assert [r[1] for r in results if r[0] == "conflict"] == ["NO_SINGLE_STORE"]
    assert stock(sf, "S2", sku) == (1, 1)


def test_2_partly_unavailable_cart_reserves_nothing(sf, ctx):
    with sf() as s:
        skus = s.execute(select(func.min(Reservation.sku))).all()
    a = common_sku(sf)
    from sqlalchemy import text
    with sf() as s:
        b = s.execute(text("SELECT sku FROM inventory GROUP BY sku HAVING count(*) = 3 ORDER BY sku OFFSET 1 LIMIT 1")).scalar()
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, a, 10)
        set_stock(sf, st, b, 0)  # b unavailable everywhere
    with pytest.raises(Conflict) as e:
        place(sf, ctx, items={a: 2, b: 1})
    assert e.value.code == "NO_SINGLE_STORE"
    assert set(e.value.details["shortages"]) == {"S1", "S2", "S3"}
    for st in ("S1", "S2", "S3"):
        assert stock(sf, st, a) == (10, 0)
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Order)).scalar() == 0
        assert s.execute(select(func.count()).select_from(Reservation)).scalar() == 0
        assert s.execute(select(func.count()).select_from(Outbox)).scalar() == 0


def test_falls_back_to_next_nearest_store_with_everything(sf, ctx):
    a = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, a, 5)
    oid, first = place(sf, ctx, items={a: 1})
    set_stock(sf, first, a, 0)
    oid2, second = place(sf, ctx, items={a: 1})
    assert second != first


def test_checkout_validation(sf, ctx):
    a = common_sku(sf)
    with pytest.raises(ValidationFailed):
        place(sf, ctx, items={a: 1}, mode="SUBSTITUTE", backup="CANCEL")  # no substitute named
    with pytest.raises(ValidationFailed):
        place(sf, ctx, items={})
    with pytest.raises(ValidationFailed):
        place(sf, ctx, items={"SKU-9999": 1})


def _to_at_store(sf, ctx, bus):
    a = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, a, 10)
    on_duty(sf, ctx, "R01")
    oid, store = place(sf, ctx, items={a: 2})
    p = Pipeline(ctx, bus)
    p.drain()
    with sf() as s:
        asg = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
    with sf() as s, s.begin():
        rider_ops.accept(s, ctx, asg.rider_id, asg.id)
    with sf() as s, s.begin():
        rider_ops.arrive(s, ctx, asg.rider_id, asg.id)
    return oid, store, asg, a, p


def test_8_cannot_collect_unpacked_order(sf, ctx, mem_bus):
    oid, store, asg, sku, _ = _to_at_store(sf, ctx, mem_bus)
    with pytest.raises(Conflict) as e, sf() as s, s.begin():
        rider_ops.collect(s, ctx, asg.rider_id, asg.id)
    assert e.value.code == "CANNOT_COLLECT" and "packed" in e.value.message
    with sf() as s, s.begin():
        store_ops.start_picking(s, ctx, store, oid)
    with pytest.raises(Conflict), sf() as s, s.begin():
        rider_ops.collect(s, ctx, asg.rider_id, asg.id)
    with sf() as s:
        items = s.get(Order, oid).items
    with pytest.raises(ValidationFailed), sf() as s, s.begin():
        store_ops.mark_packed(s, ctx, store, oid)  # items not ticked
    for it in items:
        with sf() as s, s.begin():
            store_ops.set_item_picked(s, ctx, store, oid, it.id, True)
    with sf() as s, s.begin():
        store_ops.mark_packed(s, ctx, store, oid)
    with sf() as s, s.begin():
        rider_ops.collect(s, ctx, asg.rider_id, asg.id)
    assert stock(sf, store, sku) == (8, 0)  # collection reduces on_hand and reserved together
    with sf() as s:
        assert s.get(Order, oid).status == "PICKED_UP"
        assert s.get(Assignment, asg.id).status == "COLLECTED"


def test_9_cancellation_releases_stock_and_rider(sf, ctx, mem_bus):
    oid, store, asg, sku, _ = _to_at_store(sf, ctx, mem_bus)
    assert stock(sf, store, sku) == (10, 2)
    with sf() as s, s.begin():
        cancellation.cancel_order(s, ctx, oid, actor="customer:C01", reason="test", customer_id="C01")
    assert stock(sf, store, sku) == (10, 0)
    with sf() as s:
        assert s.get(Order, oid).status == "CANCELLED"
        assert s.get(Assignment, asg.id).status == "CANCELLED"
        assert s.get(Rider, asg.rider_id).status == "IDLE"
        t = s.execute(select(PickingTask).where(PickingTask.order_id == oid)).scalars().first()
        assert t is None or t.status == "CANCELLED"
        assert {r.status for r in s.execute(select(Reservation).where(Reservation.order_id == oid)).scalars()} == {"RELEASED"}


def test_9_collected_or_delivered_orders_cannot_be_cancelled(sf, ctx, mem_bus):
    oid, store, asg, sku, _ = _to_at_store(sf, ctx, mem_bus)
    with sf() as s, s.begin():
        store_ops.start_picking(s, ctx, store, oid)
    with sf() as s:
        items = s.get(Order, oid).items
    for it in items:
        with sf() as s, s.begin():
            store_ops.set_item_picked(s, ctx, store, oid, it.id, True)
    with sf() as s, s.begin():
        store_ops.mark_packed(s, ctx, store, oid)
    with sf() as s, s.begin():
        rider_ops.collect(s, ctx, asg.rider_id, asg.id)
    with pytest.raises(Conflict), sf() as s, s.begin():
        cancellation.cancel_order(s, ctx, oid, actor="t", reason="t")
    with sf() as s, s.begin():
        rider_ops.deliver(s, ctx, asg.rider_id, asg.id)
    with pytest.raises(Conflict), sf() as s, s.begin():
        cancellation.cancel_order(s, ctx, oid, actor="t", reason="t")
    with sf() as s:
        assert s.get(Order, oid).status == "DELIVERED"
        assert s.get(Rider, asg.rider_id).status == "IDLE"
    assert stock(sf, store, sku) == (8, 0)


def test_seed_twice_no_duplicates_and_no_stock_reset(sf):
    from app.adapters.db.seed import seed
    from app.config import get_settings
    sku = common_sku(sf)
    set_stock(sf, "S1", sku, 3, 1)
    with sf() as s, s.begin():
        counts = seed(s, get_settings())
    assert all(v["inserted"] == 0 for v in counts.values())
    assert stock(sf, "S1", sku) == (3, 1)
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Rider)).scalar() == 30
        assert set(s.execute(select(Rider.status)).scalars()) == {"OFF_DUTY"}
