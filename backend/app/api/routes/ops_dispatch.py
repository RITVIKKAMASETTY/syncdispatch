"""Operations dispatch intelligence routes (/api/v1/ops/dispatch/*). Ops role or an ops service account only.

Reads are compact and privacy-reduced (services/ops_dispatch.py). The only write is a manual assignment, which needs a
preview's confirmation token AND an Idempotency-Key (services/manual_dispatch.py). Used by the SyncDispatch MCP server.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.adapters.db.models import IdempotencyKey
from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import ErrorResponse
from app.domain.errors import Conflict
from app.logging import get_logger
from app.services import manual_dispatch, ops_dispatch
from app.services.dispatch import StaleSnapshot

log = get_logger("ops-dispatch")
router = APIRouter(prefix="/ops/dispatch", tags=["ops-dispatch"])
ops = require("ops")
ERR = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse},
       409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}
ID = r"^[A-Za-z0-9_-]{1,16}$"
ON_BEHALF = re.compile(r"^[A-Za-z0-9_.@:-]{1,80}$")


def _on_behalf(v: str | None) -> str | None:
    return v if v and ON_BEHALF.match(v) else None


class RiderIn(BaseModel):
    rider_id: str = Field(pattern=ID)


class AssignIn(BaseModel):
    rider_id: str = Field(pattern=ID)
    confirm_token: str = Field(min_length=20, max_length=2048)


@router.get("/config", responses=ERR)
def config(_: Principal = Depends(ops), ctx=Depends(get_ctx)):
    return ops_dispatch.dispatch_config(ctx)


@router.get("/orders", responses=ERR)
def orders(scope: str = Query("active", pattern="^(active|pending)$"), store_id: str | None = Query(None, pattern=ID),
           limit: int = Query(50, ge=1, le=200), _: Principal = Depends(ops), session: Session = Depends(get_session),
           ctx=Depends(get_ctx)):
    return ops_dispatch.list_orders(session, ctx, scope, store_id, limit)


@router.get("/orders/{order_id}", responses=ERR)
def order(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.order_detail(session, ctx, order_id)


@router.get("/riders", responses=ERR)
def riders(scope: str = Query("available", pattern="^(available|all)$"), limit: int = Query(50, ge=1, le=200),
           _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.list_riders(session, ctx, scope, limit)


@router.get("/riders/{rider_id}", responses=ERR)
def rider(rider_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.rider_detail(session, ctx, rider_id)


@router.get("/orders/{order_id}/recommend-rider", responses=ERR)
def recommend(order_id: str, top: int = Query(5, ge=1, le=20), _: Principal = Depends(ops), ctx=Depends(get_ctx)):
    return ops_dispatch.recommend_rider(ctx, order_id, top)


@router.get("/orders/{order_id}/eta", responses=ERR)
def eta(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.calculate_eta(session, ctx, order_id)


@router.get("/orders/{order_id}/eta-prediction", responses=ERR)
def eta_prediction(order_id: str, _: Principal = Depends(ops), session: Session = Depends(get_session),
                   ctx=Depends(get_ctx)):
    return ops_dispatch.predict_eta(session, ctx, order_id)


@router.get("/delays", responses=ERR)
def delays(grace_min: float = Query(2.0, ge=0, le=60), wait_min: float = Query(3.0, ge=0, le=120),
           limit: int = Query(50, ge=1, le=200), _: Principal = Depends(ops), session: Session = Depends(get_session),
           ctx=Depends(get_ctx)):
    return ops_dispatch.detect_delays(session, ctx, grace_min, wait_min, limit)


@router.get("/metrics", responses=ERR)
def metrics(window_min: int = Query(60, ge=5, le=7 * 24 * 60), store_id: str | None = Query(None, pattern=ID),
            _: Principal = Depends(ops), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.dispatch_metrics(session, ctx, window_min, store_id)


@router.get("/comparison", responses=ERR)
def comparison(window_min: int = Query(60, ge=5, le=7 * 24 * 60),
               baseline: str = Query("previous_window", pattern="^(previous_window|policy)$"),
               store_id: str | None = Query(None, pattern=ID), _: Principal = Depends(ops),
               session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return ops_dispatch.compare_performance(session, ctx, window_min, baseline, store_id)


@router.post("/route-plan", responses=ERR)
def route_plan(store_id: str | None = Query(None, pattern=ID), _: Principal = Depends(ops), ctx=Depends(get_ctx)):
    """Dry run of the smart dispatcher on the current state. Writes nothing (POST because it is an expensive compute)."""
    return ops_dispatch.optimise_routes(ctx, store_id)


@router.post("/orders/{order_id}/assign/preview", responses=ERR)
def assign_preview(order_id: str, body: RiderIn, principal: Principal = Depends(ops), ctx=Depends(get_ctx)):
    return manual_dispatch.preview(ctx, order_id, body.rider_id, principal.key)


@router.post("/orders/{order_id}/assign", responses=ERR)
def assign(order_id: str, body: AssignIn, request: Request, principal: Principal = Depends(ops),
           key: str = Depends(idempotency_key), ctx=Depends(get_ctx),
           x_on_behalf_of: str | None = Header(default=None)):
    oid = str(ops_dispatch.parse_order_id(order_id))
    with ctx.session_factory() as s:  # a repeated request replays the stored response before any new check
        if s.get(IdempotencyKey, (principal.key, key)) is not None:
            return run_command(request, ctx, principal, key, body, lambda *_: None)
    manual_dispatch.verify_token(ctx, body.confirm_token, oid, body.rider_id, principal.key)
    for attempt in range(3):
        prep = manual_dispatch.prepare_commit(ctx, oid, body.rider_id)
        try:
            resp = run_command(request, ctx, principal, key, body,
                               lambda s, c: manual_dispatch.commit(s, c, prep, body.rider_id, principal.key,
                                                                   _on_behalf(x_on_behalf_of)))
            log.info("manual_assign", order_id=oid, rider_id=body.rider_id, actor=principal.key,
                     on_behalf_of=_on_behalf(x_on_behalf_of))
            return resp
        except StaleSnapshot as e:
            log.info("manual_assign_stale_retry", order_id=oid, attempt=attempt, reason=str(e))
    raise Conflict("The order or rider kept changing while assigning. Preview again.", code="ASSIGNMENT_CONTENDED")
