"""Test helpers: run the pipeline in-process (relay + store worker + dispatch worker)."""
from __future__ import annotations

from app.services import checkout, rider_ops
from app.services.checkout import CartLine, CheckoutInput
from app.workers.dispatch_worker import make_worker as make_dispatch
from app.workers.outbox_relay import Relay
from app.workers.store_worker import make_worker as make_store


class Pipeline:
    def __init__(self, ctx, bus):
        self.ctx, self.bus = ctx, bus
        self.relay = Relay(ctx, bus)
        self.store = make_store(ctx, bus)
        self.dispatch = make_dispatch(ctx, bus)
        for w in (self.store, self.dispatch):
            w.ensure_groups()

    def drain(self, rounds: int = 20) -> int:
        total = 0
        for _ in range(rounds):
            n = self.relay.run_once()
            n += self.store.run_once(block_ms=None)
            n += self.dispatch.run_once(block_ms=None)
            total += n
            if n == 0:
                break
        return total


def place(sf, ctx, customer="C01", location=None, items=None, mode="SEND_REST", backup=None):
    """Same order as the API: road routing first (outside the transaction), then the stock transaction."""
    loc = location or customer
    prep = checkout.prepare(ctx, loc)
    with sf() as s, s.begin():
        o = checkout.place_order(s, ctx, customer, CheckoutInput(
            location_id=loc,
            items=[CartLine(sku, qty) for sku, qty in (items or {}).items()],
            missing_item_mode=mode, missing_item_backup=backup), prep)
        return o.id, o.store_id


def on_duty(sf, ctx, *rider_ids):
    for r in rider_ids:
        with sf() as s, s.begin():
            rider_ops.go_on_duty(s, ctx, r)
