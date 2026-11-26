"""Fake RoutingProvider: straight-line distance x 1.3 at 20 km/h. A TEMPORARY ESTIMATE."""
from __future__ import annotations

import time

from app.adapters.routing.faults import FaultControl
from app.domain.geo import haversine_km
from app.ports import GeoPoint, Route

TEMPORARY_LABEL = "temporary estimate"


class RoutingFailure(Exception):
    pass


class FakeRoutingProvider:
    name = "fake-straight-line"

    def __init__(self, detour: float, speed_kmh: float, faults: FaultControl | None = None, slow_ms: int = 1000):
        self.detour = detour
        self.speed_kmh = speed_kmh
        self.faults = faults or FaultControl()
        self.slow_ms = slow_ms

    def settings_key(self) -> str:
        return f"{self.name}|d{self.detour}|v{self.speed_kmh}"

    def route(self, origin: GeoPoint, dest: GeoPoint) -> Route:
        mode = self.faults.routing_mode()
        if mode == "fail":
            raise RoutingFailure("forced failure (development control)")
        if mode == "slow":
            time.sleep(self.slow_ms / 1000)
        km = haversine_km(origin, dest) * self.detour
        return Route(distance_km=round(km, 4), duration_s=round(km / self.speed_kmh * 3600, 2),
                     provider=self.name, label=TEMPORARY_LABEL)
