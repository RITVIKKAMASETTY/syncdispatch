"""Interfaces that later steps plug into (simulator, OSRM, ML dispatch, ML ETA).

Business rules depend only on these protocols, never on Redis, SQL or the system clock.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Protocol, Sequence


class Clock(Protocol):
    def now(self) -> datetime:
        """Timezone-aware UTC now (simulation time in later steps)."""
        ...


@dataclass(frozen=True)
class GeoPoint:
    """A location. Latitude first everywhere in HyperSpeed; only the OSRM adapter converts to lng,lat.
    point_id names a known, road-snapped point (stores, customers, rider points, delivery points)."""
    lat: float
    lng: float
    point_id: str | None = None


@dataclass(frozen=True)
class RoadLeg:
    """BASE road values (never adjusted for conditions) for one origin -> destination."""
    duration_s: float
    distance_m: float
    source: str  # "live" | "matrix" | "cache"
    data_version: str


class NoRoute:
    """A valid answer: the road network has no route (never confused with 'routing unavailable')."""
    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self) -> str:
        return "NO_ROUTE"


NO_ROUTE = NoRoute()

# A table cell: RoadLeg, NO_ROUTE, or None (= no usable data: routing unavailable for that pair)
Cell = "RoadLeg | NoRoute | None"


@dataclass(frozen=True)
class RouteShape:
    coords: tuple[tuple[float, float], ...]  # (lat, lng) pairs
    duration_s: float
    distance_m: float
    source: str  # "live" | "cache"
    data_version: str


class RoutingProvider(Protocol):
    """Road routing for one base profile ("dry" or "rain")."""
    name: str

    def table(self, profile: str, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]) -> list[list[object]]:
        """Rows = origins, columns = dests; each cell a RoadLeg or NO_ROUTE. Raises on unavailability."""
        ...

    def route(self, profile: str, a: GeoPoint, b: GeoPoint) -> "RouteShape | NoRoute": ...

    def snap(self, profile: str, p: GeoPoint) -> tuple[GeoPoint, float]: ...


@dataclass(frozen=True)
class EventEnvelope:
    event_id: str
    type: str
    entity_type: str
    entity_id: str
    version: int
    occurred_at: str
    sim_time: str
    run_id: str
    trace_id: str
    payload: dict
    order_id: str | None = None
    rider_id: str | None = None
    store_id: str | None = None
    customer_id: str | None = None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "EventEnvelope":
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__})


@dataclass(frozen=True)
class StreamMessage:
    stream: str
    message_id: str
    event: EventEnvelope
    deliveries: int = 1


class EventBus(Protocol):
    def publish(self, stream: str, event: EventEnvelope) -> str: ...

    def ensure_group(self, stream: str, group: str) -> None: ...

    def read_group(
        self, streams: Sequence[str], group: str, consumer: str, count: int, block_ms: int
    ) -> list[StreamMessage]: ...

    def claim_idle(
        self, stream: str, group: str, consumer: str, min_idle_ms: int, count: int
    ) -> list[StreamMessage]: ...

    def ack(self, stream: str, group: str, message_id: str) -> None: ...


@dataclass(frozen=True)
class RiderCandidate:
    rider_id: str
    idle_since: datetime | None
    location: GeoPoint


class DispatchPolicy(Protocol):
    name: str

    def rank(self, candidates: Iterable[RiderCandidate]) -> list[RiderCandidate]: ...


@dataclass(frozen=True)
class EtaInput:
    now: datetime
    order_created_at: datetime
    picking_started_at: datetime | None
    packed: bool
    rider_arrival_s: float | None  # None = not assigned yet
    travel_to_customer_s: float | None  # PLANNED (condition-adjusted); None = routing unavailable
    collected_at: datetime | None
    handover_s: float | None = None  # condition-specific; None = estimator default


@dataclass(frozen=True)
class EtaResult:
    eta_at: datetime | None
    label: str  # "estimate" | "planned" | "unavailable"


class EtaEstimator(Protocol):
    def estimate(self, inp: EtaInput) -> EtaResult: ...
