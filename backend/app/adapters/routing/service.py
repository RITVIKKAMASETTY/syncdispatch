"""Resilient road routing used by the whole application.

Travel time fallback order (per request):  live OSRM -> matching matrix -> matching cached result -> unavailable.
"Matching" = same map, profile, OSRM version, points and closure version. Dry data is never used for rain.
Each OSRM instance (dry, rain) has its OWN circuit breaker in each process.
Route shapes: live OSRM -> exact matching cached shape -> unavailable (never a fake straight line).

Mode "benchmark": matrix only, no network calls at all.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter, deque
from typing import Callable, Sequence

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.db.models import RouteCache, RouteShapeCache
from app.adapters.routing.breaker import BreakerConfig, BreakerOpen, CallTimeout, CircuitBreaker
from app.adapters.routing.matrix import MatrixMiss, MatrixRouting
from app.adapters.routing.osrm import OsrmBadRequest, OsrmRouting, OsrmUnavailable
from app.logging import get_logger
from app.ports import NO_ROUTE, Clock, GeoPoint, RoadLeg, RouteShape

log = get_logger("routing")
PROFILES = ("dry", "rain")


class RoutingUnavailable(Exception):
    pass


def _pkey(p: GeoPoint) -> str:
    return p.point_id or f"{p.lat:.6f},{p.lng:.6f}"


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1)


class RoutingService:
    def __init__(self, *, clock: Clock, mode: str, live: OsrmRouting | None, matrix: MatrixRouting | None,
                 data_versions: dict[str, str], breaker_cfg: BreakerConfig, process_name: str,
                 session_factory: Callable[[], Session] | None = None, closure_version: int = 0):
        if mode not in ("live", "benchmark"):
            raise ValueError(mode)
        if mode == "benchmark" and matrix is None:
            raise ValueError("benchmark mode needs matching matrices")
        self.clock, self.mode, self.live, self.matrix = clock, mode, live, matrix
        self.data_versions = data_versions
        self.closure_version = closure_version
        self.session_factory = session_factory
        self.breakers = {p: CircuitBreaker(f"osrm-{p}@{process_name}", clock, breaker_cfg, ignore=(OsrmBadRequest,))
                         for p in PROFILES}
        self._lock = threading.Lock()
        self.sources: dict[str, Counter] = {p: Counter() for p in PROFILES}
        self.latency_ms: dict[str, deque] = {p: deque(maxlen=500) for p in PROFILES}
        self._mem: dict[str, RoadLeg] = {}
        self._shapes: dict[str, RouteShape] = {}
        self.last_error: dict[str, str | None] = {p: None for p in PROFILES}

    # ------------------------------------------------------------------ helpers
    def _ckey(self, profile: str, a: GeoPoint, b: GeoPoint) -> str:
        return f"{profile}|{self.data_versions[profile]}|c{self.closure_version}|{_pkey(a)}|{_pkey(b)}"

    def _count(self, profile: str, source: str, n: int = 1) -> None:
        with self._lock:
            self.sources[profile][source] += n

    def _live(self, profile: str, fn):
        t0 = time.perf_counter()
        try:
            return self.breakers[profile].call(fn)
        finally:
            with self._lock:
                self.latency_ms[profile].append((time.perf_counter() - t0) * 1000)

    # ------------------------------------------------------------------ travel time
    def table(self, profile: str, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]) -> list[list[object]]:
        """Cells: RoadLeg (base values), NO_ROUTE, or None when no matching data exists for that pair."""
        if profile not in PROFILES:
            raise ValueError(profile)
        if not origins or not dests:
            return [[] for _ in origins]
        if self.mode == "live" and self.live is not None:
            try:
                cells = self._live(profile, lambda: self.live.table(profile, origins, dests))
                self._count(profile, "live", len(origins) * len(dests))
                self.last_error[profile] = None
                self._cache_put(profile, origins, dests, cells)
                return cells
            except OsrmBadRequest as e:  # our request was invalid: log clearly, do not trip the breaker
                log.error("osrm_bad_request", profile=profile, error=str(e))
                self.last_error[profile] = f"bad request: {e}"
            except (BreakerOpen, CallTimeout, OsrmUnavailable) as e:
                self.last_error[profile] = f"{type(e).__name__}: {e}"
                log.warning("osrm_unavailable_falling_back", profile=profile, error=str(e) or type(e).__name__,
                            breaker=self.breakers[profile].state)
        if self.matrix is not None:
            try:
                cells = self.matrix.table(profile, origins, dests)
                self._count(profile, "matrix", len(origins) * len(dests))
                return cells
            except MatrixMiss:
                pass
        if self.mode == "benchmark":
            raise RoutingUnavailable("benchmark mode: point not in matrix")
        cells = self._cache_get(profile, origins, dests)
        self._count(profile, "cache", sum(1 for r in cells for c in r if c is not None))
        self._count(profile, "unavailable", sum(1 for r in cells for c in r if c is None))
        return cells

    def leg(self, profile: str, a: GeoPoint, b: GeoPoint):
        return self.table(profile, [a], [b])[0][0]

    # ------------------------------------------------------------------ shapes (display only)
    def shape(self, profile: str, a: GeoPoint, b: GeoPoint) -> RouteShape | None:
        """Road geometry for drawing. None = 'Route line unavailable' (never a straight line)."""
        key = self._ckey(profile, a, b)
        with self._lock:
            hit = self._shapes.get(key)
        if hit is not None:  # exact match: same points, profile, data and closure version
            return RouteShape(hit.coords, hit.duration_s, hit.distance_m, "cache", hit.data_version)
        if self.mode == "live" and self.live is not None:
            try:
                r = self._live(profile, lambda: self.live.route(profile, a, b))
                if r is NO_ROUTE:
                    return None
                with self._lock:
                    if len(self._shapes) > 5000:
                        self._shapes.clear()
                    self._shapes[key] = r
                self._shape_put(key, profile, r)
                return r
            except (BreakerOpen, CallTimeout, OsrmUnavailable, OsrmBadRequest) as e:
                self.last_error[profile] = f"{type(e).__name__}: {e}"
        return self._shape_get(key)

    # ------------------------------------------------------------------ caches (base values only)
    def _cache_put(self, profile, origins, dests, cells) -> None:
        rows = []
        now = self.clock.now()
        for a, row in zip(origins, cells):
            for b, c in zip(dests, row):
                if isinstance(c, RoadLeg):
                    k = self._ckey(profile, a, b)
                    with self._lock:
                        known = k in self._mem
                        self._mem[k] = c
                    if not known:
                        rows.append({"key": k, "distance_km": c.distance_m / 1000, "duration_s": c.duration_s,
                                     "provider": profile, "label": c.data_version, "created_at": now})
        if rows and self.session_factory is not None:
            try:
                with self.session_factory() as s, s.begin():
                    s.execute(insert(RouteCache).values(rows).on_conflict_do_nothing())
            except Exception as e:  # the cache must never break routing
                log.warning("route_cache_write_failed", error=str(e).splitlines()[0])

    def _cache_get(self, profile, origins, dests) -> list[list[object]]:
        keys = {(i, j): self._ckey(profile, a, b) for i, a in enumerate(origins) for j, b in enumerate(dests)}
        found: dict[str, RoadLeg] = {}
        with self._lock:
            for k in keys.values():
                if k in self._mem:
                    m = self._mem[k]
                    found[k] = RoadLeg(m.duration_s, m.distance_m, "cache", m.data_version)
        missing = [k for k in keys.values() if k not in found]
        if missing and self.session_factory is not None:
            try:
                with self.session_factory() as s:
                    for row in s.query(RouteCache).filter(RouteCache.key.in_(missing)):
                        found[row.key] = RoadLeg(row.duration_s, row.distance_km * 1000, "cache", row.label)
            except Exception as e:
                log.warning("route_cache_read_failed", error=str(e).splitlines()[0])
        return [[found[keys[(i, j)]] if keys[(i, j)] in found else None for j in range(len(dests))]
                for i in range(len(origins))]

    def _shape_put(self, key: str, profile: str, r: RouteShape) -> None:
        if self.session_factory is None:
            return
        try:
            with self.session_factory() as s, s.begin():
                s.execute(insert(RouteShapeCache).values(
                    key=key, profile=profile, data_version=r.data_version, closure_version=self.closure_version,
                    coords=[list(c) for c in r.coords], duration_s=r.duration_s, distance_m=r.distance_m,
                    created_at=self.clock.now()).on_conflict_do_nothing())
        except Exception as e:
            log.warning("route_shape_cache_write_failed", error=str(e).splitlines()[0])

    def _shape_get(self, key: str) -> RouteShape | None:
        if self.session_factory is None:
            return None
        try:
            with self.session_factory() as s:
                row = s.get(RouteShapeCache, key)
                if row:
                    return RouteShape(tuple(tuple(c) for c in row.coords), row.duration_s, row.distance_m, "cache",
                                      row.data_version)
        except Exception as e:
            log.warning("route_shape_cache_read_failed", error=str(e).splitlines()[0])
        return None

    # ------------------------------------------------------------------ ops
    def snapshot(self) -> dict:
        out = {"mode": self.mode, "closure_version": self.closure_version,
               "matrix": self.matrix.versions() if self.matrix else None, "instances": {}}
        for p in PROFILES:
            b = self.breakers[p].snapshot()
            with self._lock:
                lat = list(self.latency_ms[p])
                src = dict(self.sources[p])
            out["instances"][p] = {
                "breaker": b, "data_version": self.data_versions.get(p),
                "latency_ms": {"n": len(lat), "p50": _pct(lat, 0.5), "p95": _pct(lat, 0.95), "max": round(max(lat), 1) if lat else None},
                "sources": src, "last_error": self.last_error[p],
            }
        return out

    def breaker_states(self) -> dict:
        return {p: self.breakers[p].state for p in PROFILES}

    def describe(self) -> str:
        return json.dumps(self.snapshot())
