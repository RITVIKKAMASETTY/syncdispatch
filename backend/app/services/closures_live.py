"""Step 6 live flooded / closed roads (shared rule: domain.closures).

* A rider report closes the section for NEW routes at once (until an operator checks it).
* The operator check either confirms the flood (closed) or clears the report.
* A section reopens only when the world shows it clear AND an operator confirms.
* travel_conditions.closure_version names the closed set; route caches key on it, so open-road data is never reused
  after a closure. Every new route (checkout store choice, dispatch, smart dispatch, capacity, standby, transfers)
  goes through `allowed()`: a leg that cannot be PROVED to avoid every closed section is refused (the trip is held)
  unless a matrix built for exactly this closure version is loaded.
"""
from __future__ import annotations

import time

from sqlalchemy import select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import RoadClosure, TravelCondition
from app.domain import closures as CL
from app.domain import events as E
from app.domain.errors import NotFound, ValidationFailed
from app.services.common import audit, raise_alert, request_dispatch_for_waiting
from app.services.step6_common import decision, rules, sections

_CACHE: dict = {"t": 0.0, "state": CL.ClosureState(), "proof": {}}


def ensure_rows(session) -> None:
    have = {r.section_id for r in session.execute(select(RoadClosure)).scalars()}
    for sid, sec in sections().items():
        if sid not in have:
            session.add(RoadClosure(section_id=sid, name=sec.name, status="OPEN", flooded=False, version=1))
    session.flush()


def state(session) -> CL.ClosureState:
    rows = session.execute(select(RoadClosure)).scalars().all()
    closed = frozenset(r.section_id for r in rows if r.status in ("REPORTED", "CLOSED", "CLEAR_SEEN"))
    return CL.ClosureState(closed=closed, flooded=frozenset(r.section_id for r in rows if r.flooded),
                           reported=frozenset(r.section_id for r in rows if r.status == "REPORTED"),
                           clear_seen=frozenset(r.section_id for r in rows if r.status == "CLEAR_SEEN"),
                           version=sum(r.version for r in rows))


def cached_state(ctx, max_age_s: float = 2.0) -> CL.ClosureState:
    if time.monotonic() - _CACHE["t"] > max_age_s:
        with ctx.session_factory() as s:
            _CACHE["state"] = state(s)
        _CACHE["t"] = time.monotonic()
        _CACHE["proof"] = {}
    return _CACHE["state"]


def allowed(ctx, a, b, road_m: float | None) -> bool:
    """a, b: GeoPoint-like (lat, lng) or point ids; road_m: road length of the route that would be used."""
    st = cached_state(ctx)
    if not st.closed:
        return True
    pa = _xy(ctx, a)
    pb = _xy(ctx, b)
    k = (st.closure_version, pa, pb, None if road_m is None else round(road_m, 1))
    if k not in _CACHE["proof"]:
        _CACHE["proof"][k] = CL.check_leg(st, sections(), pa, pb, road_m, float(rules()["closures"]["proof_margin_m"])).ok
    return _CACHE["proof"][k]


def _xy(ctx, p):
    if p is None:
        return None
    if isinstance(p, str):
        g = ctx.points.get(p)
        return (g.lat, g.lng) if g is not None else None
    return (p.lat, p.lng)


def _publish(session, ctx, before: CL.ClosureState, why: str, section: str, detected_at=None) -> None:
    after = state(session)
    row = session.get(TravelCondition, 1, with_for_update=True)
    if row is not None and row.closure_version != after.closure_version:
        row.closure_version = after.closure_version
        row.version += 1
        row.updated_at, row.updated_by = ctx.clock.now(), "closures"
        emit(session, ctx, E.WORLD, "TravelConditionChanged", entity_type="travel_condition", entity_id="1",
             version=row.version, payload={"condition": row.condition, "closure_version": row.closure_version,
                                           "label": "closure"})
    emit(session, ctx, E.WORLD, "RoadClosureChanged", entity_type="road_closure", entity_id=section, version=after.version,
         payload={"section": section, "closed": sorted(after.closed), "why": why})
    decision(session, ctx, "closure", f"{section}: {why}", {"closed_before": sorted(before.closed),
                                                             "closed_now": sorted(after.closed),
                                                             "rule": "closed for new routes; reopen = clear + operator"},
             entity_type="road_closure", entity_id=section,
             effect={"closure_version": after.closure_version, "new_routes_through_it": "held"}, detected_at=detected_at)
    _CACHE["t"] = 0.0
    if after.closed != before.closed:
        request_dispatch_for_waiting(session, ctx, "closure_changed", limit=50)


def _row(session, sid: str) -> RoadClosure:
    ensure_rows(session)
    r = session.get(RoadClosure, sid, with_for_update=True)
    if r is None:
        raise NotFound(f"Unknown road section {sid}.")
    return r


def rider_report(session, ctx, rider_id: str, sid: str) -> RoadClosure:
    before = state(session)
    r = _row(session, sid)
    now = ctx.clock.now()
    if r.status == "OPEN":
        r.status, r.reported_at, r.reported_by, r.version = "REPORTED", now, f"rider:{rider_id}", r.version + 1
    audit(session, ctx, f"rider:{rider_id}", "road.report", "road_closure", sid)
    raise_alert(session, ctx, "road_report", f"Rider {rider_id} reported {r.name} blocked: closed for new routes until checked.",
                severity="critical", entity_type="road_closure", entity_id=sid, dedupe_key=f"road_report:{sid}:{r.version}")
    _publish(session, ctx, before, f"rider report by {rider_id} (awaiting operator check)", sid, detected_at=now)
    return r


def operator_check(session, ctx, sid: str, blocked: bool, actor: str) -> RoadClosure:
    before = state(session)
    r = _row(session, sid)
    now = ctx.clock.now()
    r.checked_at = now
    if blocked:
        r.status, r.flooded = "CLOSED", True
    elif r.status == "REPORTED" and not r.flooded:
        r.status = "OPEN"
    r.version += 1
    audit(session, ctx, actor, "road.check", "road_closure", sid, {"blocked": blocked})
    _publish(session, ctx, before, "operator confirmed flooded" if blocked else "operator: report not confirmed", sid)
    return r


def world_clear(session, ctx, sid: str, actor: str) -> RoadClosure:
    r = _row(session, sid)
    if r.status not in ("CLOSED", "REPORTED"):
        raise ValidationFailed("This road is not closed.")
    before = state(session)
    r.status, r.clear_seen_at, r.version = "CLEAR_SEEN", ctx.clock.now(), r.version + 1
    audit(session, ctx, actor, "road.clear_seen", "road_closure", sid)
    _publish(session, ctx, before, "world shows clear (waiting for operator confirmation)", sid)
    return r


def operator_reopen(session, ctx, sid: str, actor: str) -> RoadClosure:
    r = _row(session, sid)
    st = state(session)
    _, ok = CL.on_operator_reopen(st, sid, 0.0)
    if not ok:
        raise ValidationFailed("A road reopens only when it is seen clear AND an operator confirms.")
    r.status, r.flooded, r.reopened_at, r.version = "OPEN", False, ctx.clock.now(), r.version + 1
    audit(session, ctx, actor, "road.reopen", "road_closure", sid)
    _publish(session, ctx, st, "reopened (clear + operator confirmed)", sid)
    return r


def overview(session) -> list[dict]:
    ensure_rows(session)
    coords = {x["id"]: [list(p) for p in x["coords"]] for x in rules()["closures"]["sections"]}
    return [{"section_id": r.section_id, "name": r.name, "status": r.status, "flooded": r.flooded,
             "reported_at": r.reported_at.isoformat() if r.reported_at else None, "reported_by": r.reported_by,
             "clear_seen_at": r.clear_seen_at.isoformat() if r.clear_seen_at else None,
             "coords": coords.get(r.section_id, [])}
            for r in sorted(session.execute(select(RoadClosure)).scalars(), key=lambda x: x.section_id)]
