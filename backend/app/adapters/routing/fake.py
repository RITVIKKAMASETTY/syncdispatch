"""FakeRouting: straight line x 1.3 at 20 km/h. UNIT TESTS ONLY - never on the application's live path."""
from __future__ import annotations

from typing import Sequence

from app.domain.geo import haversine_km
from app.ports import GeoPoint, RoadLeg, RouteShape


class FakeRouting:
    name = "fake"

    def __init__(self, detour: float = 1.3, speed_kmh: float = 20.0, fail: bool = False):
        self.detour, self.speed_kmh, self.fail = detour, speed_kmh, fail
        self.calls = 0

    def _leg(self, a: GeoPoint, b: GeoPoint) -> RoadLeg:
        km = haversine_km(a, b) * self.detour
        return RoadLeg(km / self.speed_kmh * 3600, km * 1000, "live", "fake-test")

    def table(self, profile: str, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]):
        self.calls += 1
        if self.fail:
            raise RuntimeError("fake failure")
        return [[self._leg(a, b) for b in dests] for a in origins]

    def route(self, profile: str, a: GeoPoint, b: GeoPoint):
        leg = self._leg(a, b)
        return RouteShape(((a.lat, a.lng), (b.lat, b.lng)), leg.duration_s, leg.distance_m, "live", "fake-test")

    def snap(self, profile: str, p: GeoPoint):
        return p, 0.0
