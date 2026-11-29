"""dispatch-worker: assigns riders from dispatch.requests. Run ONE copy (advisory lock enforced).

"No rider available" is not a failure: the order is marked waiting and the message acked.
"""
from __future__ import annotations

from app.domain import events as E
from app.domain.ledgers import DoubleBooking
from app.services import dispatch, travel_effects
from app.workers.base import ConsumerWorker, Heartbeat, SingletonLock
from app.workers.runtime import boot, engine


def prepare(ctx, ev):
    """Routing for a dispatch request, outside any transaction."""
    if ev.type == "DispatchRequested" and ctx.settings.dispatch_policy != "smart":
        return dispatch.prepare(ctx, ev.order_id or ev.entity_id)
    return None


SMART = {"dirty": False}


def handle(session, ctx, ev, prep):
    if ev.type == "DispatchRequested" and ctx.settings.dispatch_policy == "smart":
        SMART["dirty"] = True  # planned by the smart cycle loop (events grouped for <= 500 ms real time)
        return "queued_for_cycle"
    if ev.type == "DispatchRequested":
        return dispatch.dispatch_order(session, ctx, ev.order_id or ev.entity_id, prep)
    if ev.type == "TravelConditionChanged":
        return travel_effects.apply_condition_change(session, ctx, ev)
    return "ignored"


def make_worker(ctx, bus, stop=None) -> ConsumerWorker:
    return ConsumerWorker(ctx, bus, name="dispatch-worker", group=E.DISPATCH_GROUP, streams=(E.DISPATCH, E.WORLD),
                          handler=handle, prepare=prepare, stale=(dispatch.StaleSnapshot, DoubleBooking), stop=stop)


def smart_loop(ctx, stop, stats: dict) -> None:
    """Step 4 live cycle: after a dispatch event, wait up to smart_group_ms of REAL time to group events, then plan;
    also every 5 SIMULATED seconds (just-in-time releases fall due as time passes). Errors never assign anything."""
    from app.adapters.clock import speed_of
    from app.services import smart_dispatch
    from app.sim.smart_policy import make_policy
    policy = make_policy("smart")
    last = 0.0
    import time
    while not stop.stopped:
        timer = policy.cfg.get("cycle_timer_s", 5) / max(1.0, speed_of(ctx.clock))
        due = SMART["dirty"] or time.monotonic() - last >= timer
        if not due:
            stop.wait(0.05)
            continue
        if SMART["dirty"]:
            stop.wait(ctx.settings.smart_group_ms / 1000)  # group events arriving meanwhile
        SMART["dirty"] = False
        last = time.monotonic()
        try:
            t0 = time.perf_counter()
            out = smart_dispatch.cycle(ctx, policy)
            stats["last_cycle"] = {**{k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()},
                                   "total_s": round(time.perf_counter() - t0, 4)}
            stats["cycles"] = stats.get("cycles", 0) + 1
        except Exception as exc:
            stats["errors"] = stats.get("errors", 0) + 1
            rt_log.warning("smart_cycle_failed", error=f"{type(exc).__name__}: {exc}")


rt_log = None


class LeaseLock:
    """Step 7 active / standby: wait as standby until the lease is free or expired, then hold it with renewals.
    The fencing token goes into ctx.dispatch_fence and is re-checked inside every dispatcher write."""

    def __init__(self, rt, worker):
        from app.services import fencing
        self.rt, self.w, self.f = rt, worker, fencing
        self.holder = fencing.holder_id()
        self.ttl = float(rt.ctx.settings.dispatch_lease_ttl_s)

    def acquire(self, stop) -> bool:
        import threading
        warned = False
        while not stop.stopped:
            try:
                tok = self.f.acquire(engine(), self.holder, self.ttl)
            except Exception as exc:
                tok = None
                self.rt.log.warning("lease_error", error=str(exc).splitlines()[0])
            if tok is not None:
                self.rt.ctx.dispatch_fence = (self.holder, tok)
                self.w.stats["lease"] = {"holder": self.holder, "token": tok, "role": "active"}
                self.rt.log.info("dispatcher_active", token=tok)
                threading.Thread(target=self._renew, args=(tok, stop), daemon=True, name="lease-renew").start()
                return True
            if not warned:
                self.w.stats["lease"] = {"holder": self.holder, "role": "standby"}
                self.rt.log.info("dispatcher_standby_waiting_for_lease")
                warned = True
            stop.wait(self.ttl / 3)
        return False

    def _renew(self, tok, stop):
        while not stop.stopped and not getattr(self.w, "fenced", False):
            stop.wait(self.ttl / 3)
            try:
                if not self.f.renew(engine(), self.holder, tok, self.ttl):
                    self.w.fenced = True  # lease lost (e.g. this process was paused): stop; the supervisor restarts us
                    self.w.stats["lease"] = {"holder": self.holder, "token": tok, "role": "lost"}
                    self.rt.log.error("dispatcher_lease_lost", token=tok)
            except Exception as exc:
                self.rt.log.warning("lease_renew_error", error=str(exc).splitlines()[0])


def main():
    global rt_log
    rt = boot("dispatch-worker")
    rt_log = rt.log
    w = make_worker(rt.ctx, rt.bus, rt.stop)

    hb = Heartbeat(rt.ctx, "dispatch-worker", w.info).start()
    lock = SingletonLock(engine(), "dispatch-worker") if not rt.ctx.settings.dispatch_lease_enabled else \
        LeaseLock(rt, w)
    try:
        if lock.acquire(rt.stop):
            if rt.ctx.settings.dispatch_policy == "smart":  # only the lock holder plans (one planner)
                import threading
                w.stats["smart"] = {}
                threading.Thread(target=smart_loop, args=(rt.ctx, rt.stop, w.stats["smart"]), daemon=True,
                                 name="smart-cycle").start()
            w.run()
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
