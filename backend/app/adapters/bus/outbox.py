"""Transactional outbox: the state change and its event are saved in one transaction."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.adapters.db.models import Outbox
from app.ports import EventEnvelope


def emit(
    session: Session,
    ctx,
    stream: str,
    type_: str,
    *,
    entity_type: str,
    entity_id: str,
    version: int,
    payload: dict | None = None,
    order_id=None,
    rider_id=None,
    store_id=None,
    customer_id=None,
) -> EventEnvelope:
    now = ctx.clock.now()
    ev = EventEnvelope(
        event_id=str(uuid.uuid4()),
        type=type_,
        entity_type=entity_type,
        entity_id=str(entity_id),
        version=int(version),
        occurred_at=now.isoformat(),
        sim_time=now.isoformat(),  # the clock's time: real time in the demo, the shared run clock in live replay
        run_id=getattr(ctx, "run_id", None) or ctx.settings.run_id,
        trace_id=ctx.trace_id,
        payload=payload or {},
        order_id=str(order_id) if order_id else None,
        rider_id=rider_id,
        store_id=store_id,
        customer_id=customer_id,
    )
    session.add(Outbox(stream=stream, event_id=uuid.UUID(ev.event_id), event=ev.to_dict(), created_at=now))
    return ev
