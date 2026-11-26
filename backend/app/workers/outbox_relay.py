"""outbox-relay: publishes outbox rows to Redis, then marks them published. Run ONE copy.

A crash between XADD and the commit makes the row publish again: consumers are idempotent.
Published rows are kept.
"""
from __future__ import annotations

import redis
from sqlalchemy import select

from app.adapters.db.models import Outbox
from app.logging import get_logger
from app.ports import EventEnvelope
from app.workers.base import Heartbeat, SingletonLock, backoff_delays
from app.workers.runtime import boot, engine


class Relay:
    def __init__(self, ctx, bus, stop=None, batch: int = 200):
        self.ctx, self.bus, self.stop, self.batch = ctx, bus, stop, batch
        self.stats = {"published": 0, "redis": "unknown", "unpublished_seen": 0}
        self.ctx_log = get_logger("outbox-relay")

    def run_once(self) -> int:
        with self.ctx.session_factory() as s, s.begin():
            rows = s.execute(select(Outbox).where(Outbox.published_at.is_(None)).order_by(Outbox.id)
                             .limit(self.batch).with_for_update(skip_locked=True)).scalars().all()
            for row in rows:
                row.attempts += 1
                self.bus.publish(row.stream, EventEnvelope.from_dict(row.event))
                row.published_at = self.ctx.clock.now()
            self.stats["unpublished_seen"] = len(rows)
        self.stats["published"] += len(rows)
        return len(rows)

    def run(self):
        delays = None
        while not self.stop.stopped:
            try:
                n = self.run_once()
                self.stats["redis"] = "up"
                delays = None
                if n == 0:
                    self.stop.wait(0.1)
            except (redis.ConnectionError, redis.TimeoutError) as exc:
                self.stats["redis"] = "down"
                delays = delays or backoff_delays(1000, base=0.5, cap=10)
                d = next(delays)
                self.ctx_log.warning("redis_unavailable_retrying", error=str(exc), retry_in_s=round(d, 2))
                self.stop.wait(d)

    def info(self):
        return dict(self.stats)


def main():
    rt = boot("outbox-relay")
    relay = Relay(rt.ctx, rt.bus, rt.stop)
    hb = Heartbeat(rt.ctx, "outbox-relay", relay.info).start()
    lock = SingletonLock(engine(), "outbox-relay")
    try:
        if lock.acquire(rt.stop):
            relay.run()
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
