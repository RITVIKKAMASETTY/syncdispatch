"""Request dependencies and the idempotent command runner."""
from __future__ import annotations

import hashlib
from typing import Any, Callable, Iterator

import orjson
from fastapi import Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.db.models import IdempotencyKey
from app.api.auth import Principal
from app.services.context import ServiceContext
from app.workers.base import retry_transient


def get_ctx(request: Request) -> ServiceContext:
    ctx: ServiceContext = request.app.state.ctx
    return ctx.with_trace(getattr(request.state, "trace_id", None))


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.ctx.session_factory() as s:
        yield s


def idempotency_key(idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")) -> str:
    if not idempotency_key or not (8 <= len(idempotency_key) <= 128):
        raise HTTPException(400, detail={"code": "IDEMPOTENCY_KEY_REQUIRED",
                                         "message": "Send an Idempotency-Key header (8-128 characters)."})
    return idempotency_key


def request_hash(request: Request, body: Any) -> str:
    raw = orjson.dumps({"m": request.method, "p": request.url.path, "b": jsonable_encoder(body)},
                       option=orjson.OPT_SORT_KEYS)
    return hashlib.sha256(raw).hexdigest()


def run_command(request: Request, ctx: ServiceContext, principal: Principal, key: str, body: Any,
                fn: Callable[[Session, ServiceContext], Any], status: int = 200) -> JSONResponse:
    """Execute a state-changing command exactly once per (principal, Idempotency-Key).

    The stored response is written in the same transaction as the state change.
    Same key + same request -> stored response replayed. Same key + different request -> 409.
    """
    h = request_hash(request, body)

    def replay(row: IdempotencyKey) -> JSONResponse:
        if row.request_hash != h:
            raise HTTPException(409, detail={"code": "IDEMPOTENCY_KEY_REUSED",
                                             "message": "This Idempotency-Key was already used for a different request."})
        return JSONResponse(row.response, status_code=row.status_code, headers={"Idempotent-Replayed": "true"})

    with ctx.session_factory() as s:
        row = s.get(IdempotencyKey, (principal.key, key))
        if row is not None:
            return replay(row)

    def tx():
        with ctx.session_factory() as s, s.begin():
            result = jsonable_encoder(fn(s, ctx))
            s.add(IdempotencyKey(principal=principal.key, key=key, request_hash=h, status_code=status,
                                 response=result, created_at=ctx.clock.now()))
            s.flush()
            return result

    try:
        result = retry_transient(tx, attempts=3)
    except IntegrityError:
        with ctx.session_factory() as s:
            row = s.get(IdempotencyKey, (principal.key, key))
        if row is not None:
            return replay(row)
        raise
    return JSONResponse(result, status_code=status)
