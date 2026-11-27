"""Live OSRM routing (two instances: dry and rain profiles).

The ONLY place in the application that converts coordinates to OSRM order (longitude, latitude) and
back. Every response's data_version must equal the expected dataset, otherwise the answer is treated
as unavailable: we never mix data versions.

Error classes:
  OsrmUnavailable  - timeout, connection error, HTTP 5xx, wrong data version  -> counts as breaker failure
  OsrmBadRequest   - OSRM rejected our request (InvalidQuery, TooBig, ...)    -> NOT a breaker failure
  NO_ROUTE         - valid answer: no route between the points                -> NOT a failure
"""
from __future__ import annotations

import threading
import time
from typing import Sequence

import httpx

from app.adapters.routing.faults import FaultControl
from app.ports import NO_ROUTE, GeoPoint, RoadLeg, RouteShape

BAD_REQUEST_CODES = {"InvalidUrl", "InvalidService", "InvalidVersion", "InvalidOptions", "InvalidQuery",
                     "InvalidValue", "NoSegment", "TooBig", "NotImplemented", "NoTable", "DisabledDataset"}
NO_ROUTE_CODES = {"NoRoute", "NoMatch", "NoTrips"}


class OsrmUnavailable(Exception):
    pass


class OsrmBadRequest(Exception):
    pass


def to_osrm(p: GeoPoint) -> str:
    """lat/lng (HyperSpeed) -> 'lng,lat' (OSRM)."""
    return f"{p.lng:.6f},{p.lat:.6f}"


def from_osrm(lnglat: Sequence[float]) -> tuple[float, float]:
    """[lng, lat] (OSRM) -> (lat, lng) (HyperSpeed)."""
    return (float(lnglat[1]), float(lnglat[0]))


class OsrmRouting:
    name = "osrm"

    def __init__(self, urls: dict[str, str], data_versions: dict[str, str], faults: FaultControl | None = None,
                 slow_ms: int = 1000, http_timeout_s: float = 2.0, max_locations: int = 250):
        self.urls = urls
        self.data_versions = data_versions
        self.faults = faults or FaultControl()
        self.slow_ms = slow_ms
        self.http_timeout_s = http_timeout_s
        self.max_locations = max_locations
        self._local = threading.local()

    def _client(self) -> httpx.Client:
        c = getattr(self._local, "client", None)
        if c is None:
            c = httpx.Client(timeout=self.http_timeout_s, limits=httpx.Limits(max_keepalive_connections=8))
            self._local.client = c
        return c

    def _get(self, profile: str, path: str) -> dict:
        mode = self.faults.routing_mode()
        if mode == "fail":
            raise OsrmUnavailable("forced failure (development control)")
        if mode == "slow":
            time.sleep(self.slow_ms / 1000)
        try:
            r = self._client().get(self.urls[profile] + path)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise OsrmUnavailable(f"{profile}: {type(e).__name__}") from e
        if r.status_code >= 500:
            raise OsrmUnavailable(f"{profile}: HTTP {r.status_code}")
        try:
            j = r.json()
        except ValueError as e:
            raise OsrmUnavailable(f"{profile}: invalid JSON (HTTP {r.status_code})") from e
        code = j.get("code")
        if code in BAD_REQUEST_CODES:
            raise OsrmBadRequest(f"{profile}: {code}: {j.get('message', '')}")
        if code not in ("Ok", *NO_ROUTE_CODES):
            raise OsrmUnavailable(f"{profile}: unexpected code {code}")
        dv = j.get("data_version")
        if code == "Ok" and dv != self.data_versions[profile]:
            raise OsrmUnavailable(f"{profile}: serves data_version {dv}, expected {self.data_versions[profile]}")
        return j

    def table(self, profile: str, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]) -> list[list[object]]:
        if len(origins) + len(dests) > self.max_locations:
            raise OsrmBadRequest(f"table of {len(origins)}+{len(dests)} locations exceeds {self.max_locations}")
        coords = ";".join(to_osrm(p) for p in [*origins, *dests])
        src = ";".join(str(i) for i in range(len(origins)))
        dst = ";".join(str(i) for i in range(len(origins), len(origins) + len(dests)))
        j = self._get(profile, f"/table/v1/driving/{coords}?sources={src}&destinations={dst}"
                               "&annotations=duration,distance")
        if j["code"] != "Ok":
            return [[NO_ROUTE for _ in dests] for _ in origins]
        dv = j.get("data_version")
        return [[NO_ROUTE if d is None else RoadLeg(float(d), float(m), "live", dv)
                 for d, m in zip(drow, mrow)] for drow, mrow in zip(j["durations"], j["distances"])]

    def route(self, profile: str, a: GeoPoint, b: GeoPoint):
        j = self._get(profile, f"/route/v1/driving/{to_osrm(a)};{to_osrm(b)}"
                               "?overview=full&geometries=geojson&steps=false")
        if j["code"] != "Ok":
            return NO_ROUTE
        r = j["routes"][0]
        coords = tuple(from_osrm(c) for c in r["geometry"]["coordinates"])
        return RouteShape(coords, float(r["duration"]), float(r["distance"]), "live", j.get("data_version"))

    def snap(self, profile: str, p: GeoPoint) -> tuple[GeoPoint, float]:
        j = self._get(profile, f"/nearest/v1/driving/{to_osrm(p)}?number=1")
        w = j["waypoints"][0]
        lat, lng = from_osrm(w["location"])
        return GeoPoint(lat, lng), float(w["distance"])
