"""store-worker: creates picking tasks from picking.tasks. Several copies may run."""
from __future__ import annotations

from app.domain import events as E
from app.services import store_ops
from app.workers.base import ConsumerWorker, Heartbeat
from app.workers.runtime import boot


def handle(session, ctx, ev):
    if ev.type != "PickingTaskRequested":
        return "ignored"
    return store_ops.ensure_picking_task(session, ctx, ev.order_id or ev.entity_id)


def make_worker(ctx, bus, stop=None) -> ConsumerWorker:
    w = ConsumerWorker(ctx, bus, name="store-worker", group=E.STORE_GROUP, streams=(E.PICKING,),
                       handler=handle, stop=stop)
    w.report_breaker = False  # the store worker makes no routing calls
    return w


def main():
    rt = boot("store-worker")
    w = make_worker(rt.ctx, rt.bus, rt.stop)
    hb = Heartbeat(rt.ctx, "store-worker", w.info).start()
    try:
        w.run()
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
