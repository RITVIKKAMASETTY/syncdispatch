"""Rider routes. A rider sees only their own tasks and offers."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.auth import Principal, require
from app.api.deps import get_ctx, get_session, idempotency_key, run_command
from app.api.schemas import AcceptOut, ErrorResponse, RiderMe, RoadMapOut
from app.services import map_views, queries, rider_ops

router = APIRouter(prefix="/rider", tags=["rider"])
rider = require("rider")
ERR = {404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}


@router.get("/me", response_model=RiderMe)
def me(p: Principal = Depends(rider), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    return queries.rider_me(session, ctx, p.subject)


@router.get("/map", response_model=RoadMapOut)
def rider_map(p: Principal = Depends(rider), session: Session = Depends(get_session), ctx=Depends(get_ctx)):
    """Own offer / task only: planned route to the store, then to the customer."""
    return map_views.rider_map(session, ctx, p.subject)


def _cmd(request, ctx, p, key, body, action):
    def fn(s, c):
        action(s, c)
        s.flush()
        return queries.rider_me(s, c, p.subject)
    return run_command(request, ctx, p, key, body, fn)


@router.post("/duty/on", response_model=RiderMe, responses=ERR)
def duty_on(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return _cmd(request, ctx, p, key, {}, lambda s, c: rider_ops.go_on_duty(s, c, p.subject))


@router.post("/duty/off", response_model=RiderMe, responses=ERR)
def duty_off(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
    return _cmd(request, ctx, p, key, {}, lambda s, c: rider_ops.go_off_duty(s, c, p.subject))


@router.post("/break/start", response_model=RiderMe, responses=ERR)
def break_start(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
                ctx=Depends(get_ctx)):
    return _cmd(request, ctx, p, key, {}, lambda s, c: rider_ops.start_break(s, c, p.subject))


@router.post("/break/end", response_model=RiderMe, responses=ERR)
def break_end(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
              ctx=Depends(get_ctx)):
    return _cmd(request, ctx, p, key, {}, lambda s, c: rider_ops.end_break(s, c, p.subject))


@router.post("/return/arrived", response_model=RiderMe, responses=ERR)
def return_arrived(request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
                   ctx=Depends(get_ctx)):
    """Step 3: the rider rode back after a delivery and is now at the store (eligible for offers again)."""
    return _cmd(request, ctx, p, key, {}, lambda s, c: rider_ops.return_arrived(s, c, p.subject))


@router.post("/assignments/{assignment_id}/accept", response_model=AcceptOut, responses=ERR)
def accept(assignment_id: str, request: Request, p: Principal = Depends(rider), key: str = Depends(idempotency_key),
           ctx=Depends(get_ctx)):
    def fn(s, c):
        res = rider_ops.accept(s, c, p.subject, assignment_id)
        s.flush()
        return {"accepted": res.accepted, "reasons": res.reasons, "me": queries.rider_me(s, c, p.subject)}
    return run_command(request, ctx, p, key, {"assignment_id": assignment_id}, fn)


def _assignment_route(name, action):
    def handler(assignment_id: str, request: Request, p: Principal = Depends(rider),
                key: str = Depends(idempotency_key), ctx=Depends(get_ctx)):
        return _cmd(request, ctx, p, key, {"assignment_id": assignment_id},
                    lambda s, c: action(s, c, p.subject, assignment_id))
    handler.__name__ = name
    router.add_api_route(f"/assignments/{{assignment_id}}/{name}", handler, methods=["POST"],
                         response_model=RiderMe, responses=ERR, name=name)


_assignment_route("decline", rider_ops.decline)
_assignment_route("arrive", rider_ops.arrive)
_assignment_route("collect", rider_ops.collect)
_assignment_route("deliver", rider_ops.deliver)
