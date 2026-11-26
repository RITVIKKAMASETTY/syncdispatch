"""dispatch-worker: assigns riders from dispatch.requests. Run ONE copy (advisory lock enforced).

"No rider available" is not a failure: the order is marked waiting and the message acked.
"""
from __future__ import annotations

from app.domain import events as E
from app.services import dispatch
from app.workers.base import ConsumerWorker, Heartbeat, SingletonLock
from app.workers.runtime import boot, engine


def handle(session, ctx, ev):
    if ev.type != "DispatchRequested":
        return "ignored"
    return dispatch.dispatch_order(session, ctx, ev.order_id or ev.entity_id)


def make_worker(ctx, bus, stop=None) -> ConsumerWorker:
    return ConsumerWorker(ctx, bus, name="dispatch-worker", group=E.DISPATCH_GROUP, streams=(E.DISPATCH,),
                          handler=handle, stop=stop)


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
