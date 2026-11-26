"""Resilient router: provider behind a circuit breaker, with a cached-result fallback.

If the provider fails (or the breaker is open) we use a cached route for the same origin,
destination and routing settings. If none exists we raise RoutingUnavailable: callers then
show "ETA unavailable" and hold new assignment.
"""
from __future__ import annotations

import threading
from typing import Callable

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.db.models import RouteCache
from app.adapters.routing.breaker import CircuitBreaker
from app.logging import get_logger
from app.ports import Clock, GeoPoint, Route, RoutingProvider

log = get_logger("routing")


class RoutingUnavailable(Exception):
    pass


def cache_key(provider: RoutingProvider, a: GeoPoint, b: GeoPoint) -> str:
    return f"{provider.settings_key()}|{a.lat:.5f},{a.lng:.5f}|{b.lat:.5f},{b.lng:.5f}"


class ResilientRouter:
    def __init__(self, provider: RoutingProvider, breaker: CircuitBreaker, clock: Clock,
                 session_factory: Callable[[], Session] | None = None):
        self.provider = provider
        self.breaker = breaker
        self.clock = clock
        self.session_factory = session_factory
        self._mem: dict[str, Route] = {}
        self._lock = threading.Lock()
        self.fallbacks = 0
        self.unavailable = 0

    def route(self, a: GeoPoint, b: GeoPoint) -> Route:
        key = cache_key(self.provider, a, b)
        try:
            r = self.breaker.call(lambda: self.provider.route(a, b))
        except Exception as exc:
            cached = self._cache_get(key)
            if cached is not None:
                self.fallbacks += 1
                return Route(cached.distance_km, cached.duration_s, cached.provider, cached.label, cached=True)
            self.unavailable += 1
            log.warning("routing_unavailable", error=str(exc) or type(exc).__name__, breaker=self.breaker.state)
            raise RoutingUnavailable(str(exc) or type(exc).__name__) from exc
        self._cache_put(key, r)
        return r

    def _cache_get(self, key: str) -> Route | None:
        with self._lock:
            if key in self._mem:
                return self._mem[key]
        if self.session_factory is None:
            return None
        try:
            with self.session_factory() as s:
                row = s.get(RouteCache, key)
                if row:
                    r = Route(row.distance_km, row.duration_s, row.provider, row.label)
                    with self._lock:
                        self._mem[key] = r
                    return r
        except Exception as exc:  # cache problems must not break routing fallback logic
            log.warning("route_cache_read_failed", error=str(exc))
        return None

    def _cache_put(self, key: str, r: Route) -> None:
        with self._lock:
            known = key in self._mem
            self._mem[key] = r
        if known or self.session_factory is None:
            return
        try:
            with self.session_factory() as s, s.begin():
                s.execute(
                    insert(RouteCache)
                    .values(key=key, distance_km=r.distance_km, duration_s=r.duration_s,
                            provider=r.provider, label=r.label, created_at=self.clock.now())
                    .on_conflict_do_nothing()
                )
        except Exception as exc:
            log.warning("route_cache_write_failed", error=str(exc))

    def snapshot(self) -> dict:
        snap = self.breaker.snapshot()
        snap.update({"provider": self.provider.name, "fallbacks": self.fallbacks, "unavailable": self.unavailable})
        return snap
