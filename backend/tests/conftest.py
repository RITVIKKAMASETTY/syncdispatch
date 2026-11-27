"""Test fixtures. Tests ALWAYS use the separate test database and the separate test Redis.

Safety: before any app module is imported we point DATABASE_URL/REDIS_URL at the TEST_* values
and refuse to run unless the database name ends with "_test".
"""
from __future__ import annotations

import os
from pathlib import Path


def _load_env() -> dict:
    env = {}
    p = Path(__file__).resolve().parents[2] / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


_env = _load_env()
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or _env["TEST_DATABASE_URL"]
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL") or _env["TEST_REDIS_URL"]
os.environ.setdefault("RUN_ID", "test")
os.environ["DEV_CONTROLS"] = "true"
# road routing in tests: the TEST OSRM copies only (tests may stop these, never the demo ones)
os.environ["OSRM_DRY_PORT"] = os.environ.get("TEST_OSRM_DRY_PORT") or _env.get("TEST_OSRM_DRY_PORT", "5111")
os.environ["OSRM_RAIN_PORT"] = os.environ.get("TEST_OSRM_RAIN_PORT") or _env.get("TEST_OSRM_RAIN_PORT", "5112")
os.environ.setdefault("ROUTING_MODE", "live")
os.environ.setdefault("LOG_LEVEL", "WARNING")
assert os.environ["DATABASE_URL"].rsplit("/", 1)[-1].endswith("_test"), "refusing to run tests on a non-test DB"
assert os.environ["REDIS_URL"] != _env.get("REDIS_URL"), "refusing to run tests on the demo Redis"

import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import pytest  # noqa: E402
import redis as redis_lib  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.adapters.bus.memory import InMemoryEventBus  # noqa: E402
from app.adapters.bus.redis_streams import RedisEventBus, make_redis  # noqa: E402
from app.adapters.clock import FakeClock  # noqa: E402
from app.adapters.db.models import Base, Inventory  # noqa: E402
from app.adapters.db.seed import seed  # noqa: E402
from app.adapters.db.session import get_engine, get_sessionmaker  # noqa: E402
from app.adapters.routing.faults import FaultControl  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.logging import configure_logging  # noqa: E402
from app.services.context import build_context  # noqa: E402
from app.workers.migrate import alembic_config  # noqa: E402

configure_logging("tests")

TABLES = [t.name for t in reversed(Base.metadata.sorted_tables)]


@pytest.fixture(scope="session", autouse=True)
def schema():
    from alembic import command

    eng = get_engine()
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    cfg = alembic_config(os.environ["DATABASE_URL"])
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")
    yield


@pytest.fixture
def sf():
    return get_sessionmaker()


@pytest.fixture(autouse=True)
def clean_db(sf):
    with sf() as s, s.begin():
        s.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        seed(s, get_settings())
    yield


@pytest.fixture
def clock():
    return FakeClock(datetime(2026, 1, 5, 4, 30, tzinfo=timezone.utc))  # 10:00 IST, a Monday


@pytest.fixture
def ctx(sf, clock):
    return build_context("test", sf, clock=clock, faults=FaultControl(enabled=True))


@pytest.fixture
def mem_bus():
    return InMemoryEventBus()


@pytest.fixture
def redis_client():
    r = make_redis(os.environ["REDIS_URL"])
    try:
        r.ping()
    except redis_lib.ConnectionError:
        pytest.skip("test Redis is not running (python scripts/dev.py test starts it)")
    r.flushdb()
    yield r
    try:
        r.flushdb()
    except redis_lib.ConnectionError:
        pass


@pytest.fixture
def redis_bus(redis_client):
    return RedisEventBus(redis_client)


# ---------------------------------------------------------------- helpers

def set_stock(sf, store_id: str, sku: str, on_hand: int, reserved: int = 0):
    with sf() as s, s.begin():
        inv = s.get(Inventory, (store_id, sku))
        if inv is None:
            s.add(Inventory(store_id=store_id, sku=sku, on_hand=on_hand, reserved=reserved, version=1))
        else:
            inv.on_hand, inv.reserved = on_hand, reserved


def stock(sf, store_id: str, sku: str) -> tuple[int, int]:
    with sf() as s:
        inv = s.get(Inventory, (store_id, sku))
        return (inv.on_hand, inv.reserved) if inv else (0, 0)


def common_sku(sf) -> str:
    """A SKU carried by every store."""
    with sf() as s:
        rows = s.execute(text("SELECT sku FROM inventory GROUP BY sku HAVING count(*) = 3 ORDER BY sku LIMIT 1")).scalar()
        return rows


def new_key() -> str:
    return uuid.uuid4().hex
