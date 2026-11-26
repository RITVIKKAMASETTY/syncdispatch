"""Recovery tests (10, 11, 12). These stop, wipe or kill ONLY the test Redis container and
test worker subprocesses. They never touch demo data or your local PostgreSQL."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import redis as redis_lib
from sqlalchemy import func, select

from app.adapters.bus.redis_streams import RedisEventBus, make_redis
from app.adapters.db.models import Outbox, PickingTask, ProcessedEvent
from app.domain import events as E
from app.services import maintenance
from app.workers.outbox_relay import Relay
from app.workers.store_worker import make_worker as make_store
from tests.conftest import common_sku, set_stock
from tests.helpers import Pipeline, place

pytestmark = pytest.mark.resilience
ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"


def compose(*args):
    return subprocess.run(["docker", "compose", "--project-directory", str(ROOT), "-f", str(ROOT / "docker-compose.yml"),
                           "--profile", "test", *args], capture_output=True, text=True, timeout=120)


def wait_redis(url, up=True, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            make_redis(url).ping()
            if up:
                return
        except redis_lib.ConnectionError:
            if not up:
                return
        time.sleep(0.3)
    raise AssertionError("test redis did not reach expected state")


def tasks(sf) -> int:
    with sf() as s:
        return s.execute(select(func.count()).select_from(PickingTask)).scalar()


def stocked(sf):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, 20)
    return sku


def test_10_redis_stopped_order_saved_then_continues(sf, ctx, redis_client):
    url = os.environ["REDIS_URL"]
    sku = stocked(sf)
    r = compose("stop", "redis-test")
    assert r.returncode == 0, r.stderr
    try:
        wait_redis(url, up=False)
        oid, _ = place(sf, ctx, items={sku: 1})  # PostgreSQL only: succeeds while Redis is down
        relay = Relay(ctx, RedisEventBus(make_redis(url)))
        with pytest.raises(redis_lib.ConnectionError):
            relay.run_once()
        with sf() as s:
            assert s.execute(select(func.count()).select_from(Outbox).where(Outbox.published_at.is_(None))).scalar() >= 4
    finally:
        r = compose("up", "-d", "--wait", "redis-test")
        assert r.returncode == 0, r.stderr
    wait_redis(url)
    bus = RedisEventBus(make_redis(url))
    Pipeline(ctx, bus).drain()
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Outbox).where(Outbox.published_at.is_(None))).scalar() == 0
        t = s.execute(select(PickingTask).where(PickingTask.order_id == oid)).scalars().one()
        assert t.status == "NEW"


def test_11_wiped_test_redis_recovers_without_duplicates(sf, ctx, clock, redis_client):
    sku = stocked(sf)
    bus = RedisEventBus(redis_client)
    oid, _ = place(sf, ctx, items={sku: 1})
    p = Pipeline(ctx, bus)
    p.relay.run_once()  # events are in Redis, not yet consumed
    redis_client.flushdb()  # lose ALL test Redis data, including consumer groups
    with pytest.raises(redis_lib.ResponseError, match="NOGROUP"):
        p.store.run_once(block_ms=None)
    clock.advance(31)
    assert maintenance.find_stalled(ctx) == {"picking": 1, "dispatch": 1}
    for w in (p.store, p.dispatch):
        w.ensure_groups()  # workers recreate missing groups (also done by the scheduler)
    p.drain()
    assert tasks(sf) == 1
    # wipe again and republish the same business tasks with new event ids: still one effect
    redis_client.flushdb()
    with sf() as s, s.begin():
        from app.adapters.bus.outbox import emit
        from app.adapters.db.models import Order
        o = s.get(Order, oid)
        emit(s, ctx, E.PICKING, "PickingTaskRequested", entity_type="order", entity_id=o.id, version=o.version,
             order_id=o.id, store_id=o.store_id, customer_id=o.customer_id)
    for w in (p.store, p.dispatch):
        w.ensure_groups()
    p.drain()
    assert tasks(sf) == 1


def test_12_worker_killed_after_commit_before_ack(sf, ctx, redis_client):
    sku = stocked(sf)
    bus = RedisEventBus(redis_client)
    oid, _ = place(sf, ctx, items={sku: 1})
    bus.ensure_group(E.PICKING, E.STORE_GROUP)
    Relay(ctx, bus).run_once()
    env = {**os.environ, "HS_FAULT_CRASH_AFTER_COMMIT": E.STORE_GROUP, "PROCESS_NAME": "store-worker-crashtest",
           "PYTHONUNBUFFERED": "1"}
    proc = subprocess.run([sys.executable, "-m", "app.workers.store_worker"], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 17, proc.stdout + proc.stderr  # crashed on purpose after commit
    assert tasks(sf) == 1
    pend = redis_client.xpending(E.PICKING, E.STORE_GROUP)
    assert pend["pending"] == 1  # never acknowledged
    ctx.settings = ctx.settings.model_copy(update={"claim_idle_ms": 0})
    w = make_store(ctx, bus)
    w.claim_every_s = 0
    w.run_once(block_ms=None)  # XAUTOCLAIM picks it up; processed_events makes it a no-op
    assert w.stats["duplicates"] == 1 and w.stats["processed"] == 0
    assert redis_client.xpending(E.PICKING, E.STORE_GROUP)["pending"] == 0
    assert tasks(sf) == 1
    with sf() as s:
        assert s.execute(select(func.count()).select_from(ProcessedEvent)
                         .where(ProcessedEvent.consumer_group == E.STORE_GROUP)).scalar() == 1
