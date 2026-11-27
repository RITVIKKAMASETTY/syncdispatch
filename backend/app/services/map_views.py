"""Role-scoped map views (stores, saved/last-known rider points, delivery points, planned road routes).

* Coordinates are [lat, lng] in API responses (HyperSpeed convention); the map component converts once.
* Rider markers are SAVED or LAST-KNOWN points, never live GPS. No movement is invented.
* Route lines come from live OSRM or an exact matching cached shape; otherwise the route is marked
  unavailable and the screen says "Route line unavailable" - never a straight line pretending to be a road.
* These are read-only views: no row locks are taken, so the network calls for shapes hold no locks.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.db.models import Assignment, Order, Rider, Store
from app.domain.errors import NotFound
from app.domain.states import ACTIVE_ASSIGNMENT_STATUSES, OPEN_ORDER_STATUSES, AssignmentStatus, OrderStatus
from app.ports import GeoPoint
from app.services.common import rider_point, store_point
from app.services.travel import current_condition

ATTRIBUTION = "© OpenStreetMap contributors"
ACTIVE = [s.value for s in ACTIVE_ASSIGNMENT_STATUSES]


def rider_point_label(point_id: str | None) -> str:
    if point_id and point_id.startswith("RS-"):
        return "saved start point"
    return "last-known point (last delivery)" if point_id else "saved point"


def _pt(id_: str, kind: str, p: GeoPoint, label: str, **extra) -> dict:
    return {"id": id_, "kind": kind, "lat": p.lat, "lng": p.lng, "label": label, **extra}


def _delivery_point(ctx, o: Order) -> GeoPoint:
    return (ctx.points.get(o.delivery_point_id) if o.delivery_point_id else None) or GeoPoint(o.delivery_lat, o.delivery_lng)


class _Ctx:
    def __init__(self, ctx, session: Session):
        self.ctx = ctx
        self.state = current_condition(session)
        self.profile = ctx.planner.profile(self.state)

    def route(self, id_: str, kind: str, order_id, a: GeoPoint, b: GeoPoint) -> dict:
        shape = self.ctx.routing.shape(self.profile, a, b)
        if shape is None:
            return {"id": id_, "kind": kind, "order_id": str(order_id), "available": False, "source": None,
                    "profile": self.profile, "points": [], "duration_s": None, "distance_m": None}
        return {"id": id_, "kind": kind, "order_id": str(order_id), "available": True, "source": shape.source,
                "profile": self.profile, "points": [list(c) for c in shape.coords],
                "duration_s": shape.duration_s, "distance_m": shape.distance_m}

    def meta(self) -> dict:
        return {"condition": self.state.condition, "condition_version": self.state.version, "profile": self.profile,
                "attribution": ATTRIBUTION,
                "note": "Rider markers are saved or last-known points, not live positions. Route lines are planned "
                        "road routes; times are road estimates under the current travel condition."}


def customer_order_map(session: Session, ctx, customer_id: str, order_id: str) -> dict:
    try:
        o = session.get(Order, uuid.UUID(order_id))
    except ValueError:
        o = None
    if o is None or o.customer_id != customer_id:
        raise NotFound("Order not found.")
    mc = _Ctx(ctx, session)
    st = store_point(ctx, session.get(Store, o.store_id))
    dest = _delivery_point(ctx, o)
    return {**mc.meta(),
            "points": [_pt(o.store_id, "store", st, "your store"), _pt("delivery", "delivery", dest, "delivery point")],
            "routes": [mc.route(f"{o.id}:to_customer", "to_customer", o.id, st, dest)],
            "eta_at": o.eta_at.isoformat() if o.eta_at else None, "eta_label": o.eta_label}


def _assignment_rows(session: Session, where) -> list[tuple[Assignment, Order, Rider]]:
    return session.execute(
        select(Assignment, Order, Rider).join(Order, Order.id == Assignment.order_id)
        .join(Rider, Rider.id == Assignment.rider_id).where(Assignment.status.in_(ACTIVE), *where)
        .order_by(Assignment.offered_at)
    ).all()


def _trip_legs(mc: _Ctx, ctx, a: Assignment, o: Order, r: Rider, st: GeoPoint) -> list[dict]:
    """Planned legs still ahead: rider point -> store until collected, then store -> customer."""
    legs = []
    if a.status in (AssignmentStatus.OFFERED, AssignmentStatus.ACCEPTED):
        legs.append(mc.route(f"{a.id}:to_store", "to_store", o.id, rider_point(ctx, r), st))
    legs.append(mc.route(f"{a.id}:to_customer", "to_customer", o.id, st, _delivery_point(ctx, o)))
    return legs


def store_map(session: Session, ctx, store_id: str) -> dict:
    store = session.get(Store, store_id)
    if store is None:
        raise NotFound("Unknown store.")
    mc = _Ctx(ctx, session)
    st = store_point(ctx, store)
    points = [_pt(store.id, "store", st, store.name)]
    routes = []
    for a, o, r in _assignment_rows(session, [Order.store_id == store_id]):
        points.append(_pt(r.id, "rider", rider_point(ctx, r), rider_point_label(r.point_id), status=a.status,
                          name=r.name.replace(" (demo rider)", ""), order_id=str(o.id)))
        if a.status == AssignmentStatus.COLLECTED:
            points.append(_pt(f"delivery:{o.id}", "delivery", _delivery_point(ctx, o), "delivery point", order_id=str(o.id)))
        routes += _trip_legs(mc, ctx, a, o, r, st)
    return {**mc.meta(), "points": points, "routes": routes}


def rider_map(session: Session, ctx, rider_id: str) -> dict:
    r = session.get(Rider, rider_id)
    if r is None:
        raise NotFound("Unknown rider.")
    mc = _Ctx(ctx, session)
    points = [_pt(r.id, "rider", rider_point(ctx, r), rider_point_label(r.point_id), status=r.status, name="you")]
    routes = []
    rows = _assignment_rows(session, [Assignment.rider_id == rider_id])
    for a, o, _ in rows[:1]:  # only the rider's own current offer or task
        st = store_point(ctx, session.get(Store, o.store_id))
        points.append(_pt(o.store_id, "store", st, "pick up here"))
        points.append(_pt(f"delivery:{o.id}", "delivery", _delivery_point(ctx, o), "drop here", order_id=str(o.id)))
        routes += _trip_legs(mc, ctx, a, o, r, st)
    return {**mc.meta(), "points": points, "routes": routes}


def ops_road_map(session: Session, ctx, max_routes: int = 80) -> dict:
    mc = _Ctx(ctx, session)
    points = []
    stores = {s.id: s for s in session.execute(select(Store).order_by(Store.id)).scalars()}
    for s in stores.values():
        points.append(_pt(s.id, "store", store_point(ctx, s), s.name))
    for r in session.execute(select(Rider).order_by(Rider.id)).scalars():
        points.append(_pt(r.id, "rider", rider_point(ctx, r), rider_point_label(r.point_id), status=r.status,
                          name=r.name.replace(" (demo rider)", "")))
    open_orders = session.execute(select(Order).where(Order.status.in_([s.value for s in OPEN_ORDER_STATUSES]))
                                  .order_by(Order.created_at.desc())).scalars().all()
    for o in open_orders:
        points.append(_pt(f"delivery:{o.id}", "delivery", _delivery_point(ctx, o), "active customer point",
                          order_id=str(o.id), status=o.status))
    routes = []
    assigned = set()
    for a, o, r in _assignment_rows(session, []):
        assigned.add(o.id)
        routes += _trip_legs(mc, ctx, a, o, r, store_point(ctx, stores[o.store_id]))
    for o in open_orders:  # not yet assigned: the planned store -> customer route
        if o.id not in assigned and o.status != OrderStatus.PICKED_UP:
            routes.append(mc.route(f"{o.id}:to_customer", "to_customer", o.id, store_point(ctx, stores[o.store_id]),
                                   _delivery_point(ctx, o)))
    truncated = len(routes) > max_routes
    return {**mc.meta(), "points": points, "routes": routes[:max_routes], "routes_truncated": truncated}
