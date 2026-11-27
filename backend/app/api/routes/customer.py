"""Customer routes. A customer sees and changes only their own orders."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import CancelIn, CatalogOut, CheckoutIn, ErrorResponse, LocationOut, OrderList, OrderOut, RoadMapOut
from app.domain.errors import Conflict, NotFound
from app.services import cancellation, checkout, map_views, queries

router = APIRouter(prefix="/customer", tags=["customer"])
customer = require("customer")
ERR = {400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse},
       422: {"model": ErrorResponse}}


def _uuid(v: str):
    try:
        return uuid.UUID(v)
    except ValueError:
        raise NotFound("Order not found.")


@router.get("/catalog", response_model=CatalogOut)
def get_catalog(q: str | None = Query(default=None, max_length=60), category: str | None = None,
                limit: int = Query(default=60, ge=1, le=200), offset: int = Query(default=0, ge=0),
                _: Principal = Depends(customer), session: Session = Depends(get_session)):
    return queries.catalog(session, q, category, limit, offset)


@router.get("/locations", response_model=list[LocationOut])
def get_locations(_: Principal = Depends(customer), session: Session = Depends(get_session)):
    return queries.locations(session)


@router.get("/orders", response_model=OrderList)
def list_orders(p: Principal = Depends(customer), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return {"orders": queries.customer_orders(session, p.subject, ctx.clock.now())}


@router.get("/orders/{order_id}", response_model=OrderOut, responses=ERR)
def get_order(order_id: str, p: Principal = Depends(customer), session: Session = Depends(get_session),
              ctx=Depends(get_ctx)):
    return queries.order_for_customer(session, p.subject, order_id, ctx.clock.now())


@router.get("/orders/{order_id}/map", response_model=RoadMapOut, responses=ERR)
def order_map(order_id: str, p: Principal = Depends(customer), session: Session = Depends(get_session),
              ctx=Depends(get_ctx)):
    """Own order only: the store, the delivery point and the planned delivery route."""
    return map_views.customer_order_map(session, ctx, p.subject, order_id)


@router.post("/orders", response_model=OrderOut, status_code=201, responses=ERR)
def place_order(body: CheckoutIn, request: Request, p: Principal = Depends(customer),
                key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    req = checkout.CheckoutInput(
        location_id=body.location_id,
        items=[checkout.CartLine(i.sku, i.qty, i.substitute_sku) for i in body.items],
        missing_item_mode=body.missing_item_mode, missing_item_backup=body.missing_item_backup)
    for attempt in range(3):
        # road routing happens HERE, before the stock transaction (no lock held during network calls)
        prep = checkout.prepare(ctx, body.location_id)

        def fn(s, c, prep=prep):
            o = checkout.place_order(s, c, p.subject, req, prep)
            s.flush()
            return queries.orders_out(s, [o], c.clock.now())[0]
        try:
            return run_command(request, ctx, p, key, body.model_dump(), fn, status=201)
        except checkout.StaleRouting:
            if attempt == 2:
                raise
        except Conflict as e:
            if e.code in ("NO_SINGLE_STORE", "REFUSED_CAPACITY"):
                checkout.record_refusal(ctx, p.subject, body.location_id, e.code, e.details, key)
            raise


@router.post("/orders/{order_id}/cancel", response_model=OrderOut, responses=ERR)
def cancel(order_id: str, request: Request, body: CancelIn | None = None, p: Principal = Depends(customer),
           key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    reason = (body.reason if body else None) or "customer_request"

    def fn(s, c):
        o = cancellation.cancel_order(s, c, _uuid(order_id), actor=p.key, reason=reason, customer_id=p.subject)
        s.flush()
        return queries.orders_out(s, [o], c.clock.now())[0]
    return run_command(request, ctx, p, key, {"order_id": order_id, "reason": reason}, fn)
