"""conditions-worker (Step 6, ruleset v2): Rain Mode and Rider Shortage Mode every simulated minute, checkout hold and
recovery-reply timeouts every 10 simulated seconds, stock transfer suggestions every 15 simulated minutes.

Run ONE copy (advisory lock). Separate process: slow work here never blocks dispatch. Each round is its own
transaction; a failed round is logged and retried next time (the rules are idempotent per reading / per level).
"""
from __future__ import annotations

from app.adapters.clock import speed_of
from app.workers.base import Heartbeat, SingletonLock
from app.workers.runtime import boot, engine


def main():
    rt = boot("conditions-worker")
    stats: dict = {"rounds": 0, "errors": 0, "rain": None, "shortage": None, "holds_expired": 0, "replies_timed_out": 0,
                   "transfers": None}
    hb = Heartbeat(rt.ctx, "conditions-worker", lambda: stats).start()
    lock = SingletonLock(engine(), "conditions-worker")
    try:
        if not lock.acquire(rt.stop):
            return
        from app.services import (closures_live, rain_live, recovery_live, shortage_live, transfers_live)
        with rt.ctx.session_factory() as s, s.begin():
            closures_live.ensure_rows(s)
            rain_live.load(s)
            shortage_live.load(s)
        tick = 0
        while not rt.stop.stopped:
            for name, every, fn in (("rain", 6, rain_live.run_round), ("shortage", 6, shortage_live.run_round),
                                    ("transfers", 90, transfers_live.run_round)):
                if tick % every == 0:
                    try:
                        stats[name] = fn(rt.ctx)
                    except Exception as exc:
                        stats["errors"] += 1
                        rt.log.warning(f"{name}_round_failed", error=f"{type(exc).__name__}: {exc}")
            try:
                stats["holds_expired"] += recovery_live.expire_holds(rt.ctx)
                stats["replies_timed_out"] += recovery_live.expire_cases(rt.ctx)
            except Exception as exc:
                stats["errors"] += 1
                rt.log.warning("timeouts_failed", error=f"{type(exc).__name__}: {exc}")
            stats["rounds"] += 1
            tick += 1
            rt.stop.wait(max(0.5, 10.0 / max(1.0, speed_of(rt.ctx.clock))))  # 10 simulated seconds
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
