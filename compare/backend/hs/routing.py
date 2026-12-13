"""Road travel times and shapes from OSRM (two-wheeler profile), with a straight-line fallback.

One OSRM /table call per run gives road distance and free-flow time between every
point the run uses (stores, customers, rider starts). Evening traffic multiplies
free-flow time by TRAFFIC_FACTOR. Positions that are not in the table (a rider
partway along a road) use a straight-line estimate calibrated on the table.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import httpx

from .world import MAX_SPEED_KMH, ROAD_FACTOR, SPEED_KMH, haversine_km

OSRM_URL = os.environ.get("HS_OSRM_URL", "http://127.0.0.1:5121")
RAIN_OSRM_URL = os.environ.get("HS_OSRM_RAIN_URL", "http://127.0.0.1:5122")   # same map, rain profile (20 km/h cap)
RAIN_MAX_KMH = 20.0            # wet-road safety cap, same as the rain OSRM profile
RAIN_SLOWDOWN = 1.4            # fallback when the rain OSRM is not running: dry time x 1.4
TRAFFIC_FACTOR = 1.3        # evening peak vs free flow (same value as the main project's 19:00 factor)


def _key(p) -> tuple[float, float]:
    return (round(p[0], 6), round(p[1], 6))


def osrm_available(url: str | None = None) -> bool:
    url = url or OSRM_URL
    if not url:
        return False
    # Not running (connection refused) -> False at once. Running but busy (timeout, dropped
    # connection) -> retry with longer timeouts, so a loaded OSRM never silently turns a run
    # into straight-line distances.
    for timeout in (1.5, 4.0, 10.0):
        try:
            r = httpx.get(f"{url}/nearest/v1/driving/77.5946,12.9716", timeout=timeout)
            return r.status_code == 200 and r.json().get("code") == "Ok"
        except httpx.ConnectError:
            return False
        except Exception:
            continue
    return False


def snap(lat: float, lng: float) -> tuple[float, float] | None:
    """Nearest road point (OSRM), or None when OSRM is unavailable."""
    try:
        r = httpx.get(f"{OSRM_URL}/nearest/v1/driving/{lng},{lat}", timeout=2.0).json()
        if r.get("code") == "Ok":
            lo, la = r["waypoints"][0]["location"]
            return (round(la, 6), round(lo, 6))
    except Exception:
        pass
    return None


class Router:
    def __init__(self, points: list, use_osrm: bool | None = None, url: str | None = None,
                 max_kmh: float = MAX_SPEED_KMH):
        self.url = url or OSRM_URL
        self.max_kmh = max_kmh
        self.now = 0.0
        self.idx: dict[tuple[float, float], int] = {}
        for p in points:
            self.idx.setdefault(_key(p), len(self.idx))
        self.dur = self.dist = None
        self.mode = "straight-line"
        self.km_factor = ROAD_FACTOR
        self.s_per_km = 3600.0 / SPEED_KMH
        if use_osrm is None:
            use_osrm = osrm_available(self.url)
        if use_osrm and len(self.idx) > 1:
            self._load_table()

    def _load_table(self):
        pts = list(self.idx)
        coords = ";".join(f"{lng},{lat}" for lat, lng in pts)
        for attempt in range(3):     # a busy OSRM can drop a connection: retry before failing
            try:
                resp = httpx.get(f"{self.url}/table/v1/driving/{coords}",
                                 params={"annotations": "duration,distance"}, timeout=60.0)
                break
            except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError):
                if attempt == 2:
                    raise
        data = resp.json()
        if data.get("code") != "Ok":
            raise RuntimeError(f"OSRM table failed: {data.get('code')} {data.get('message')}")
        self.dur, self.dist = data["durations"], data["distances"]
        self.mode = "osrm"
        # calibrate the straight-line fallback on this table (median road/straight and s per road km)
        ratios, paces = [], []
        for i in range(0, len(pts), max(1, len(pts) // 40)):
            for j in range(0, len(pts), max(1, len(pts) // 40)):
                h = haversine_km(pts[i], pts[j])
                if h > 0.3 and self.dist[i][j]:
                    ratios.append(self.dist[i][j] / 1000 / h)
                    paces.append(self.dur[i][j] * TRAFFIC_FACTOR / (self.dist[i][j] / 1000))
        if ratios:
            ratios.sort(); paces.sort()
            self.km_factor = ratios[len(ratios) // 2]
            self.s_per_km = paces[len(paces) // 2]

    def km(self, a, b) -> float:
        if self.dist is not None:
            i, j = self.idx.get(_key(a)), self.idx.get(_key(b))
            if i is not None and j is not None and self.dist[i][j] is not None:
                return self.dist[i][j] / 1000.0
        return haversine_km(a, b) * self.km_factor

    def time(self, a, b) -> float:
        """Expected travel seconds, never faster than the safety speed cap."""
        km = self.km(a, b)
        t = None
        if self.dur is not None:
            i, j = self.idx.get(_key(a)), self.idx.get(_key(b))
            if i is not None and j is not None and self.dur[i][j] is not None:
                t = self.dur[i][j] * TRAFFIC_FACTOR
        if t is None:
            t = km * self.s_per_km
        return max(t, km / self.max_kmh * 3600.0)

    def raining(self, t: float | None = None) -> bool:
        return False


class WeatherRouter:
    """Dry roads, or the rain network while it is raining at the current simulation time.

    The simulator sets `now` before handling each event, so every travel estimate and every
    actual leg uses the weather of the moment it is decided. Positions and indexes are shared.
    """

    def __init__(self, dry: Router, rain: Router | None, windows: list[tuple[float, float]]):
        self.dry, self.rain, self.windows = dry, rain, windows
        self.now = 0.0
        self.mode = dry.mode

    def raining(self, t: float | None = None) -> bool:
        t = self.now if t is None else t
        return any(a <= t < b for a, b in self.windows)

    @property
    def max_kmh(self) -> float:
        return RAIN_MAX_KMH if self.raining() else self.dry.max_kmh

    def km(self, a, b) -> float:
        if self.raining() and self.rain is not None:
            return self.rain.km(a, b)
        return self.dry.km(a, b)

    def time(self, a, b) -> float:
        if not self.raining():
            return self.dry.time(a, b)
        if self.rain is not None:
            return self.rain.time(a, b)
        km = self.dry.km(a, b)
        return max(self.dry.time(a, b) * RAIN_SLOWDOWN, km / RAIN_MAX_KMH * 3600.0)


@lru_cache(maxsize=50000)
def _route_shape(a: tuple[float, float], b: tuple[float, float], url: str | None = None) -> tuple[tuple[float, float], ...] | None:
    try:
        r = httpx.get(f"{url or OSRM_URL}/route/v1/driving/{a[1]},{a[0]};{b[1]},{b[0]}",
                      params={"overview": "simplified", "geometries": "geojson"}, timeout=5.0).json()
        if r.get("code") == "Ok":
            return tuple((round(la, 5), round(lo, 5)) for lo, la in r["routes"][0]["geometry"]["coordinates"])
    except Exception:
        pass
    return None


def attach_shapes(legs: list[dict], rain_ok: bool = False) -> int:
    """Add a road polyline to every leg (in place). Legs ridden in rain use the rain network's route
    when it is running (it avoids some roads). Returns how many legs got a road shape."""
    def url(l):
        return RAIN_OSRM_URL if l.get("rain") and rain_ok else OSRM_URL
    keys = {(_key(l["from"]), _key(l["to"]), url(l)) for l in legs if l["from"] != l["to"]}
    with ThreadPoolExecutor(max_workers=12) as ex:
        shapes = dict(zip(keys, ex.map(lambda k: _route_shape(*k), keys)))
    n = 0
    for l in legs:
        s = shapes.get((_key(l["from"]), _key(l["to"]), url(l)))
        if s and len(s) >= 2:
            l["path"] = [list(l["from"])] + [list(p) for p in s[1:-1]] + [list(l["to"])]
            n += 1
    return n
