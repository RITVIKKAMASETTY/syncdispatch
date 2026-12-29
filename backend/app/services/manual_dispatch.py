"""Manual rider assignment by operations (dashboard or the SyncDispatch MCP server). Two steps:

1. preview(): every check the live dispatcher makes (order dispatchable, no active assignment, rider idle and not
   excluded, full road trip planned, Safety Guard) - read-only - plus a short-lived signed confirmation token bound
   to (order, rider, the caller).
2. commit(): requires that token. Re-reads everything and writes through the SAME code path as the live baseline
   dispatcher (services.dispatch.dispatch_order) restricted to the chosen rider: order row lock, rider row lock
   (SKIP LOCKED) with version check, Safety Guard, and the unique indexes "one active assignment per order" and
   "one active assignment per rider". The result is an OFFER to that rider (status OFFERED), exactly like an automatic
   assignment: the rider accepts in the rider app, or the offer expires after OFFER_TIMEOUT_SECONDS.
Called inside run_command (Idempotency-Key): a repeated request returns the stored response, never a second offer.
"""
from __future__ import annotations

import time
from dataclasses import replace

import jwt

from app.adapters.db.models import Assignment, Order, Rider
from app.domain.errors import Conflict, Forbidden, NotFound, SafetyBlocked
from app.services.common import active_assignment, audit
from app.services.ops_dispatch import _prepare, _unavailable_reason, evaluate_candidates, parse_order_id

PURPOSE = "assign-confirm"
MANUAL_POLICY = "manual_ops"


def _excluded_reason(ctx, prep, rider_id: str) -> None:
    """Explain why a rider is not among the idle candidates of this order (raises)."""
    from sqlalchemy import select

    from app.services.dispatch import EXCLUDED_AFTER
    with ctx.session_factory() as s:
        r = s.get(Rider, rider_id)
        if r is None:
            raise NotFound(f"Rider {rider_id} not found.", code="RIDER_NOT_FOUND")
        why = _unavailable_reason(r, ctx.clock.now())
        if why:
            raise Conflict(f"Rider {rider_id} is not available: {why}.", code="RIDER_NOT_AVAILABLE",
                           details={"rider_status": r.status})
        prev = s.execute(select(Assignment.status).where(
            Assignment.order_id == prep.order_id, Assignment.rider_id == rider_id,
            Assignment.status.in_(EXCLUDED_AFTER))).scalars().first()
        if prev:
            raise Conflict(f"Rider {rider_id} already had this order ({prev}) and is excluded from it.",
                           code="RIDER_EXCLUDED_FOR_ORDER", details={"previous_status": prev})
    raise Conflict(f"Rider {rider_id} cannot take this order right now.", code="RIDER_NOT_AVAILABLE")


def _check(ctx, order_id: str, rider_id: str):
    prep = _prepare(ctx, order_id)
    if rider_id not in {c.rider_id for c in prep.candidates}:
        _excluded_reason(ctx, prep, rider_id)
    ev = evaluate_candidates(ctx, prep, [rider_id])
    row = ev["rows"][0]
    return prep, ev, row


def issue_token(ctx, order_id: str, rider_id: str, principal_key: str) -> tuple[str, int]:
    exp = int(time.time()) + ctx.settings.assign_confirm_ttl_s
    tok = jwt.encode({"purpose": PURPOSE, "order_id": order_id, "rider_id": rider_id, "sub": principal_key,
                      "exp": exp}, ctx.settings.jwt_secret, algorithm="HS256")
    return tok, exp


def verify_token(ctx, token: str, order_id: str, rider_id: str, principal_key: str) -> None:
    try:
        c = jwt.decode(token, ctx.settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError:
        raise Conflict("The confirmation has expired. Preview the assignment again.", code="CONFIRMATION_EXPIRED")
    except jwt.PyJWTError:
        raise Forbidden("Invalid confirmation token.", code="CONFIRMATION_INVALID")
    if c.get("purpose") != PURPOSE or c.get("order_id") != order_id or c.get("rider_id") != rider_id:
        raise Forbidden("This confirmation token was issued for a different order or rider.", code="CONFIRMATION_MISMATCH")
    if c.get("sub") != principal_key:
        raise Forbidden("This confirmation token was issued to a different caller.", code="CONFIRMATION_MISMATCH")


def preview(ctx, order_id: str, rider_id: str, principal_key: str) -> dict:
    oid = str(parse_order_id(order_id))
    prep, ev, row = _check(ctx, oid, rider_id)
    out = {"order_id": oid, "rider_id": rider_id, "evaluated_at": ev["evaluated_at"], "condition": ev["condition"],
           "checks": {"order_dispatchable": True, "order_has_no_active_assignment": True, "rider_idle_and_eligible": True,
                      "safety_guard_allowed": row["allowed"]},
           "trip": {k: row.get(k) for k in ("to_store_min", "to_store_km", "wait_at_store_min", "to_customer_min",
                                            "handover_min", "estimated_delivery_in_min", "eta_estimated_at",
                                            "cautious_trip_min", "trip_km", "route_source")},
           "blocked_reasons": row["reasons"]}
    if not row["allowed"]:
        out.update({"can_assign": False, "confirm_token": None, "confirm_expires_at": None,
                    "message": f"The Safety Guard blocks this trip: {', '.join(row['reasons']) or 'no road data'}."})
        return out
    tok, exp = issue_token(ctx, oid, rider_id, principal_key)
    out.update({"can_assign": True, "confirm_token": tok, "confirm_expires_at": exp,
                "message": f"Ready. Confirm within {ctx.settings.assign_confirm_ttl_s} s to offer this order to "
                           f"{rider_id}. The rider then accepts in the rider app (or the offer expires after "
                           f"{ctx.settings.offer_timeout_seconds} s)."})
    return out


def prepare_commit(ctx, order_id: str, rider_id: str):
    """Network part (road table), outside any transaction. Raises a domain error if the assignment is impossible."""
    prep, _, row = _check(ctx, order_id, rider_id)
    if not row["allowed"]:
        raise SafetyBlocked(f"The Safety Guard blocks this trip: {', '.join(row['reasons']) or 'no road data'}.",
                            details={"reasons": row["reasons"]})
    return replace(prep, candidates=[c for c in prep.candidates if c.rider_id == rider_id])


def commit(session, ctx, prep, rider_id: str, actor: str, on_behalf_of: str | None) -> dict:
    """Inside the run_command transaction. Any failure raises, so nothing is written."""
    from app.services.dispatch import dispatch_order

    outcome = dispatch_order(session, ctx, prep.order_id, prep)
    if outcome == "already_assigned":
        a = active_assignment(session, prep.order_id)
        raise Conflict("Another assignment was made for this order a moment ago.", code="ORDER_ALREADY_ASSIGNED",
                       details={"rider_id": a.rider_id if a else None})
    if outcome == "not_dispatchable":
        raise Conflict("The order can no longer get a rider.", code="ORDER_NOT_DISPATCHABLE")
    if outcome != "offered":
        raise Conflict(f"The assignment could not be made ({outcome}). Preview again.", code="ASSIGNMENT_NOT_MADE",
                       details={"outcome": outcome})
    a = active_assignment(session, prep.order_id)
    if a is None or a.rider_id != rider_id:  # cannot happen: only the chosen rider was a candidate
        raise Conflict("The assignment went to a different rider; rolled back.", code="ASSIGNMENT_NOT_MADE")
    a.policy = MANUAL_POLICY
    session.flush()
    audit(session, ctx, actor, "assignment.manual_offer", "assignment", a.id,
          {"order_id": str(prep.order_id), "rider_id": rider_id, "on_behalf_of": on_behalf_of})
    o = session.get(Order, prep.order_id)
    return {"assigned": True, "assignment_id": str(a.id), "order_id": str(prep.order_id), "rider_id": rider_id,
            "assignment_status": a.status, "order_status": o.status, "offered_at": a.offered_at.isoformat(),
            "offer_expires_at": a.expires_at.isoformat(),
            "planned_trip_min": round((a.plan_to_store_s + a.plan_wait_s + a.plan_to_customer_s + a.plan_handover_s) / 60, 1),
            "message": f"Order offered to {rider_id}. It becomes ACCEPTED when the rider accepts in the rider app; "
                       f"otherwise the offer expires at {a.expires_at.isoformat()} and dispatch tries again."}
