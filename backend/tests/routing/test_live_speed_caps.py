"""Required tests 1 (part) and 3 (part): real routes on the built Bengaluru datasets.

Runs against the TEST OSRM services (osrm-dry-test / osrm-rain-test).

Tolerance (documented, measured 2026-11-26 on 41,800+ segments per profile):
  * OSRM stores segment durations rounded to the nearest 0.1 s, so an INNER segment passes if
        duration >= distance / cap_m_per_s - 0.05 s
  * the FIRST and LAST segments are partial (the route starts/ends mid-segment) and OSRM splits their
    stored duration proportionally, adding a little more rounding; they pass at - 0.15 s
    (largest observed: 0.123 s).
  * every route's average speed must be <= the cap with no tolerance.
"""
from __future__ import annotations

import json
import os
import random
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.osrm

ROOT = Path(__file__).resolve().parents[3]
ZONE = json.loads((ROOT / "map" / "zone.json").read_text())
MANIFEST = json.loads((ROOT / "map" / "manifest.json").read_text())
CAPS = {"dry": 30.0, "rain": 20.0}
PORTS = {"dry": int(os.environ.get("TEST_OSRM_DRY_PORT", 5111)), "rain": int(os.environ.get("TEST_OSRM_RAIN_PORT", 5112))}
INNER_TOLERANCE_S = 0.05
PARTIAL_TOLERANCE_S = 0.15


def get(profile: str, path: str) -> dict:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORTS[profile]}{path}", timeout=10) as r:
            return json.loads(r.read())
    except OSError as e:
        pytest.skip(f"test OSRM ({profile}) not running: {e} (python3 scripts/dev.py test starts it)")


def random_points(n: int, seed: int) -> list[tuple[float, float]]:
    rng = random.Random(seed)
    b = ZONE["bbox"]
    pad = 0.01
    return [(rng.uniform(b["min_lat"] + pad, b["max_lat"] - pad), rng.uniform(b["min_lng"] + pad, b["max_lng"] - pad))
            for _ in range(n)]


@pytest.mark.parametrize("profile", ["dry", "rain"])
def test_server_serves_the_recorded_dataset(profile):
    j = get(profile, f"/nearest/v1/driving/{ZONE['center']['lng']},{ZONE['center']['lat']}")
    assert j["code"] == "Ok"
    assert j["data_version"] == MANIFEST["osrm"][profile]["data_version"]


@pytest.mark.parametrize("profile", ["dry", "rain"])
def test_every_segment_of_200_random_routes_follows_the_cap(profile):
    cap = CAPS[profile]
    cap_ms = cap / 3.6
    pts = random_points(400, seed={"dry": 11, "rain": 12}[profile])
    checked = routes = 0
    worst_excess = 0.0
    for a, b in zip(pts[::2], pts[1::2]):
        j = get(profile, f"/route/v1/driving/{a[1]},{a[0]};{b[1]},{b[0]}?overview=false&annotations=distance,duration")
        if j["code"] != "Ok":
            continue
        routes += 1
        r = j["routes"][0]
        assert r["distance"] / r["duration"] * 3.6 <= cap, "route average above cap"
        ann = r["legs"][0]["annotation"]
        last = len(ann["distance"]) - 1
        for i, (d, t) in enumerate(zip(ann["distance"], ann["duration"])):
            checked += 1
            excess = d / cap_ms - t  # seconds faster than the cap allows
            tol = PARTIAL_TOLERANCE_S if i in (0, last) else INNER_TOLERANCE_S
            if i not in (0, last):
                worst_excess = max(worst_excess, excess)
            assert excess <= tol + 1e-9, f"segment {i}: {d:.2f} m in {t} s = {d / max(t, 1e-9) * 3.6:.1f} km/h"
    assert routes >= 190 and checked > 10_000
    print(f"{profile}: {routes} routes, {checked} segments, worst inner excess {worst_excess:.3f} s (tolerance 0.05 s)")


def test_longitude_latitude_order_is_correct():
    """Bengaluru is at lat ~12.97, lng ~77.59. Swapped order would land in the sea off Somalia
    (lat 77 is invalid; lng 12.97/lat 77.59 is in the Arctic) and must not snap anywhere near the zone."""
    c = ZONE["center"]
    ok = get("dry", f"/nearest/v1/driving/{c['lng']},{c['lat']}")
    assert ok["code"] == "Ok" and ok["waypoints"][0]["distance"] < 200
    lng, lat = ok["waypoints"][0]["location"]  # OSRM answers [lng, lat] too
    assert 77.5 < lng < 77.7 and 12.9 < lat < 13.1
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORTS['dry']}/nearest/v1/driving/{c['lat']},{c['lng']}",
                                    timeout=10) as r:
            swapped = json.loads(r.read())
    except urllib.error.HTTPError as e:
        swapped = json.loads(e.read())
    assert swapped["code"] != "Ok" or swapped["waypoints"][0]["distance"] > 1_000_000
