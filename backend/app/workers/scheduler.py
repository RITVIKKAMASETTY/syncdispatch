"""scheduler: expires offers, ends breaks, retries waiting orders, finds stalled work,
checks active-trip safety and lateness, and recreates missing consumer groups. Run ONE copy."""
from __future__ import annotations

import time

from app.adapters.clock import speed_of
from app.domain import events as E
from app.services import maintenance as M
from app.workers.base import Heartbeat, SingletonLock
from app.workers.runtime import boot, engine

GROUPS = ((E.PICKING, E.STORE_GROUP), (E.DISPATCH, E.DISPATCH_GROUP), (E.WORLD, E.DISPATCH_GROUP))


class Scheduler:
    def __init__(self, ctx, bus, stop, log):
        self.ctx, self.bus, self.stop, self.log = ctx, bus, stop, log
        s = ctx.settings
        # (name, every seconds, job, business-time?) - business jobs keep their SIMULATED-time resolution under
        # an accelerated run clock (their wall interval shrinks with the speed); infrastructure jobs stay in wall time
        self.jobs = [
            ("expire_offers", 1.0, lambda: M.expire_offers(ctx), True),
            ("end_breaks", 5.0, lambda: M.end_breaks(ctx), True),
            ("retry_waiting", 15.0, lambda: M.retry_waiting(ctx), True),
            ("find_stalled", float(s.stall_check_seconds), lambda: M.find_stalled(ctx), False),
            ("active_trip_safety", 10.0, lambda: M.check_active_trip_safety(ctx), True),
            ("late_orders", 5.0, lambda: M.notify_late(ctx), True),
            ("split_batches", 5.0, lambda: M.split_batches(ctx), True),
            ("heartbeats", 10.0, lambda: M.check_heartbeats(ctx), False),
            ("consumer_groups", 30.0, self.ensure_groups, False),
        ]
        self.last: dict[str, float] = {}
        self.stats: dict[str, object] = {}

    def ensure_groups(self):
        for stream, group in GROUPS:
            self.bus.ensure_group(stream, group)
        return len(GROUPS)

    def tick(self):
        now = time.monotonic()
        speed = speed_of(self.ctx.clock)
        for name, every, fn, business in self.jobs:
            wall_every = max(0.2, every / speed) if business else every
            if now - self.last.get(name, -1e9) < wall_every:
                continue
            self.last[name] = now
            try:
                res = fn()
                self.stats[name] = res
                if res:
                    self.log.info("job_done", job=name, result=res)
            except Exception as exc:
                self.stats[name] = f"error: {type(exc).__name__}"
                self.log.warning("job_failed", job=name, error=str(exc).splitlines()[0])

    def run(self):
        while not self.stop.stopped:
            self.tick()
            self.stop.wait(0.1 if speed_of(self.ctx.clock) > 1 else 0.5)

    def info(self):
        return {"jobs": self.stats}


def main():
    rt = boot("scheduler")
    sch = Scheduler(rt.ctx, rt.bus, rt.stop, rt.log)
    hb = Heartbeat(rt.ctx, "scheduler", sch.info).start()
    lock = SingletonLock(engine(), "scheduler")
    try:
        if lock.acquire(rt.stop):
            sch.run()
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
