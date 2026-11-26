"""Process bootstrap shared by all workers."""
from __future__ import annotations

from dataclasses import dataclass

from app.adapters.bus.redis_streams import RedisEventBus, make_redis
from app.adapters.db.session import get_engine, get_sessionmaker
from app.config import get_settings
from app.logging import configure_logging, get_logger
from app.services.context import ServiceContext, build_context
from app.workers.base import StopFlag


@dataclass
class Runtime:
    ctx: ServiceContext
    bus: RedisEventBus
    stop: StopFlag
    log: object


def boot(name: str) -> Runtime:
    configure_logging(name)
    s = get_settings()
    ctx = build_context(name, get_sessionmaker())
    bus = RedisEventBus(make_redis(s.redis_url), maxlen=s.stream_maxlen)
    log = get_logger(name)
    log.info("process_starting", redis=s.redis_url, run_id=s.run_id)
    return Runtime(ctx, bus, StopFlag().install(), log)


def engine():
    return get_engine()
