"""Store routes. A store sees and changes only its own orders and stock."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import ErrorResponse, InventoryOut, OrderOut, PickIn, RoadMapOut, StoreQueue
from app.domain.errors import NotFound
from app.services import map_views, queries, store_ops

router = APIRouter(prefix="/store", tags=["store"])
store = require("store")
ERR = {404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}


def _id(v: str):
    try:
        return uuid.UUID(v)
    except ValueError:
        raise NotFound("Not found.")


@router.get("/queue", response_model=StoreQueue)
def queue(p: Principal = Depends(store), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return queries.store_queue(session, p.subject, ctx.clock.now())


@router.get("/map", response_model=RoadMapOut)
def store_map(p: Principal = Depends(store), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Own store only: assigned riders' saved / last-known points and their active routes."""
    return map_views.store_map(session, ctx, p.subject)


@router.get("/inventory", response_model=InventoryOut)
def inventory(q: str | None = Query(default=None, max_length=60), low: bool = False,
              limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
              p: Principal = Depends(store), session: Session = Depends(get_session)):
    return queries.store_inventory(session, p.subject, q, low, limit, offset)


def _order_cmd(request, ctx, p, key, order_id, body, action):
    def fn(s, c):
        o = action(s, c)
        s.flush()
        return queries.orders_out(s, [o], c.clock.now())[0]
    return run_command(request, ctx, p, key, {"order_id": order_id, **body}, fn)


@router.post("/orders/{order_id}/start-picking", response_model=OrderOut, responses=ERR)
def start_picking(order_id: str, request: Request, p: Principal = Depends(store),
                  key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return _order_cmd(request, ctx, p, key, order_id, {},
                      lambda s, c: store_ops.start_picking(s, c, p.subject, _id(order_id)))


@router.post("/orders/{order_id}/items/{item_id}/pick", response_model=OrderOut, responses=ERR)
def pick_item(order_id: str, item_id: str, body: PickIn, request: Request, p: Principal = Depends(store),
              key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return _order_cmd(request, ctx, p, key, order_id, {"item_id": item_id, "picked": body.picked},
                      lambda s, c: store_ops.set_item_picked(s, c, p.subject, _id(order_id), _id(item_id), body.picked))


@router.post("/orders/{order_id}/pack", response_model=OrderOut, responses=ERR)
def pack(order_id: str, request: Request, p: Principal = Depends(store),
         key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return _order_cmd(request, ctx, p, key, order_id, {},
                      lambda s, c: store_ops.mark_packed(s, c, p.subject, _id(order_id)))
