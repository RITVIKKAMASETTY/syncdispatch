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
    lat: float
    lng: float


@dataclass(frozen=True)
class Route:
    distance_km: float
    duration_s: float
    provider: str
    label: str
    cached: bool = False


class RoutingProvider(Protocol):
    name: str

    def settings_key(self) -> str:
        """Identifies routing settings, used in the route cache key."""
        ...

    def route(self, origin: GeoPoint, dest: GeoPoint) -> Route: ...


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
    travel_to_customer_s: float | None  # None = routing unavailable
    collected_at: datetime | None


@dataclass(frozen=True)
class EtaResult:
    eta_at: datetime | None
    label: str  # "estimate" | "planned" | "unavailable"


class EtaEstimator(Protocol):
    def estimate(self, inp: EtaInput) -> EtaResult: ...
