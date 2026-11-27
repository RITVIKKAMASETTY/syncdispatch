"""Travel planning and the shared travel condition.

* Base road values come from RoutingService (live / matrix / cache) for the condition's BASE PROFILE.
* Planned values = TravelRules.adjust(base, condition, departure time)  - the one adjustment point.
* The condition is persisted (travel_conditions, row 1) so every process agrees; changes go through the
  outbox on world.events. Network calls are made OUTSIDE database transactions; services store base
  values for both profiles so later re-planning (accept, condition change, ETA) needs no network call.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from sqlalchemy.orm import Session

from app.adapters.bus.outbox import emit
from app.adapters.db.models import TravelCondition
from app.adapters.routing.service import RoutingService
from app.domain import events as E
from app.domain.errors import ValidationFailed
from app.domain.travel import Condition, TravelRules
from app.ports import NO_ROUTE, GeoPoint, RoadLeg

PROFILES = ("dry", "rain")


@dataclass(frozen=True)
class ConditionState:
    condition: str
    version: int
    closure_version: int

    @property
    def tag(self) -> str:
        return f"{self.condition}@v{self.version}/c{self.closure_version}"


def current_condition(session: Session, *, lock: bool = False) -> ConditionState:
    q = session.query(TravelCondition).filter(TravelCondition.id == 1)
    if lock:
        q = q.with_for_update(read=True)  # FOR SHARE: a concurrent change waits for our commit
    row = q.one_or_none()
    if row is None:
        return ConditionState(Condition.DRY.value, 0, 0)
    return ConditionState(row.condition, row.version, row.closure_version)


def set_condition(session: Session, ctx, condition: str, actor: str) -> ConditionState:
    try:
        c = Condition(condition)
    except ValueError:
        raise ValidationFailed(f"Unknown travel condition {condition!r}.")
    row = session.get(TravelCondition, 1, with_for_update=True)
    now = ctx.clock.now()
    if row is None:
        row = TravelCondition(id=1, condition=c.value, version=1, closure_version=0, updated_at=now, updated_by=actor)
        session.add(row)
    elif row.condition != c.value:
        row.condition, row.version, row.updated_at, row.updated_by = c.value, row.version + 1, now, actor
    else:
        return ConditionState(row.condition, row.version, row.closure_version)
    session.flush()
    emit(session, ctx, E.WORLD, "TravelConditionChanged", entity_type="travel_condition", entity_id="1",
         version=row.version, payload={"condition": row.condition, "closure_version": row.closure_version,
                                       "label": "routing preview"})
    return ConditionState(row.condition, row.version, row.closure_version)


@dataclass(frozen=True)
class BaseLegs:
    """Base road legs for BOTH profiles (cells: RoadLeg | NO_ROUTE | None)."""
    dry: object
    rain: object

    def for_profile(self, profile: str):
        return self.dry if profile == "dry" else self.rain


def leg_s(cell) -> float | None:
    return cell.duration_s if isinstance(cell, RoadLeg) else None


def leg_m(cell) -> float | None:
    return cell.distance_m if isinstance(cell, RoadLeg) else None


def provenance(cell) -> dict:
    if isinstance(cell, RoadLeg):
        return {"source": cell.source, "data_version": cell.data_version}
    return {"source": "no_route" if cell is NO_ROUTE else "unavailable", "data_version": None}


class TravelPlanner:
    def __init__(self, routing: RoutingService, rules: TravelRules):
        self.routing = routing
        self.rules = rules

    # ---- network (call outside transactions) ----
    def base_table(self, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]) -> list[list[BaseLegs]]:
        """One table call per profile: both dry and rain base legs for every origin x destination."""
        dry = self.routing.table("dry", origins, dests)
        rain = self.routing.table("rain", origins, dests)
        return [[BaseLegs(dry[i][j], rain[i][j]) for j in range(len(dests))] for i in range(len(origins))]

    # ---- pure planning (no I/O) ----
    def profile(self, state: ConditionState) -> str:
        return self.rules.rule(state.condition).base_profile

    def planned(self, base_s: float | None, state: ConditionState, at: datetime) -> float | None:
        if base_s is None:
            return None
        return self.rules.adjust(base_s, state.condition, at)

    def handover_s(self, state: ConditionState) -> float:
        return self.rules.handover_s(state.condition)

    def speed_cap_kmh(self, state: ConditionState) -> float:
        return self.rules.rule(state.condition).planning_speed_cap_kmh

    def factor(self, state: ConditionState, at: datetime) -> float:
        return self.rules.factor(state.condition, at)
