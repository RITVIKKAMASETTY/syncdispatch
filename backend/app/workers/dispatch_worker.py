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
    if ev.type == "DispatchRequested":
        return dispatch.prepare(ctx, ev.order_id or ev.entity_id)
    return None


def handle(session, ctx, ev, prep):
    if ev.type == "DispatchRequested":
        return dispatch.dispatch_order(session, ctx, ev.order_id or ev.entity_id, prep)
    if ev.type == "TravelConditionChanged":
        return travel_effects.apply_condition_change(session, ctx, ev)
    return "ignored"


def make_worker(ctx, bus, stop=None) -> ConsumerWorker:
    return ConsumerWorker(ctx, bus, name="dispatch-worker", group=E.DISPATCH_GROUP, streams=(E.DISPATCH, E.WORLD),
                          handler=handle, prepare=prepare, stale=(dispatch.StaleSnapshot, DoubleBooking), stop=stop)


def main():
    rt = boot("dispatch-worker")
    w = make_worker(rt.ctx, rt.bus, rt.stop)
    hb = Heartbeat(rt.ctx, "dispatch-worker", w.info).start()
    lock = SingletonLock(engine(), "dispatch-worker")
    try:
        if lock.acquire(rt.stop):
            w.run()
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
