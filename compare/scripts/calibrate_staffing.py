"""Measure how many riders HyperSpeed needs per order, for the staffing plan (models/staffing.json).

For several order volumes (orders spread evenly over one hour, clustered customers), on dry roads and
in rain for the whole hour, it finds the smallest rider count at which HyperSpeed delivers at least TARGET of orders within the 20-min promise.
It also records each store's share of orders and picking minutes per order.

    python scripts/calibrate_staffing.py          # about 15 minutes with OSRM
"""
import json
import math
import statistics
from pathlib import Path

import _path  # noqa: F401
from hs.engine import HYPERSPEED, rain_windows, scenario_points, simulate
from hs.routing import RAIN_MAX_KMH, RAIN_OSRM_URL, Router, osrm_available
from hs.metrics import kpis
from hs.scenario import ScenarioConfig, build_scenario
from hs.world import STORES

TARGET = 85.0
VOLUMES = (40, 70, 100, 130, 160, 190)
RAIN = [{"type": "rain", "start_min": 0, "end_min": 60, "demand_boost": 0}]   # the forecast already counts rain orders
SEEDS = (501, 502, 503)
OUT = Path(__file__).resolve().parent.parent / "backend" / "models" / "staffing.json"


if not (osrm_available() and osrm_available(RAIN_OSRM_URL)):
    raise SystemExit("Needs both OSRM servers (dry :5121, rain :5122): start Docker and `docker compose up -d osrm osrm-rain`.")

SHARE = {"S1": 0.19, "S2": 0.56, "S3": 0.25}   # clustered layout, measured in an earlier run of this script


def pickers(orders: int) -> dict:
    """Enough pickers that picking never limits the sweep (3 min an order, 75% busy, at least 4)."""
    return {sid: max(4, math.ceil(orders * sh * 3.0 / 60 / 0.75)) for sid, sh in SHARE.items()}


def on_time(orders: int, riders: int, wet: bool) -> tuple[float, dict]:
    vals, last = [], None
    for seed in SEEDS:
        scen = build_scenario(ScenarioConfig(seed=seed, order_count=orders, riders=riders, demand="normal", distribution="clustered",
                                         disruptions=RAIN if wet else [], pickers_by_store=pickers(orders)))
        router = Router(scenario_points(scen))
        rain = None
        if wet and router.mode == "osrm" and osrm_available(RAIN_OSRM_URL):
            rain = Router(scenario_points(scen), url=RAIN_OSRM_URL, max_kmh=RAIN_MAX_KMH)
        res = simulate(scen, HYPERSPEED, router, rain)
        last = (scen, res)
        vals.append(kpis(scen.orders, res, riders)["onTimeRate"])
    return statistics.mean(vals), last


sweeps, shares, pick_min = {}, {s["id"]: [] for s in STORES}, []
for cond in ("dry", "rain"):
    rows = sweeps[cond] = []
    for n in VOLUMES:
        def smallest(target):
            """Smallest rider count reaching `target` on-time, by bisection (None if 120 riders do not)."""
            lo, hi, found = 2, 120, None
            while lo <= hi:
                mid = (lo + hi) // 2
                ot, (scen, res) = on_time(n, mid, cond == "rain")
                print(f"{cond:4} orders {n:3d} riders {mid:3d} on-time {ot:5.1f}%", flush=True)
                if ot >= target:
                    found, hi = (mid, ot, scen, res), mid - 1
                else:
                    lo = mid + 1
            return found
        found, reachable = smallest(TARGET), True
        if found is None:
            # more riders stop helping (wet roads make some trips longer than 20 min): take the
            # fewest riders within 1 point of the best on-time reached
            best, _ = on_time(n, 120, cond == "rain")
            found, reachable = smallest(best - 1.0), False
        riders, ot, scen, res = found
        rows.append({"ordersPerHour": n, "riders": riders, "onTime": round(ot, 1), "reachable": reachable})
        if cond == "dry":
            recs = res["orders"].values()
            for s in STORES:
                shares[s["id"]].append(sum(1 for r in recs if r["store_id"] == s["id"]) / len(recs))
            pick_min += [(r["stages"]["PICKING"]["pickS"] + r["stages"]["PICKING"]["packS"]) / 60 for r in recs if "PICKING" in r["stages"]]

out = {"targetOnTime": TARGET, "sweep": sweeps, "minRidersPerStore": 2,
       "pickMinPerOrder": round(statistics.mean(pick_min), 2), "pickerUtilisation": 0.75,
       "storeShare": {k: round(statistics.mean(v), 3) for k, v in shares.items()},
       "pickersInSweep": "enough that picking never limits riders", "seeds": list(SEEDS), "demand": "normal (even over the hour)", "distribution": "clustered"}
OUT.write_text(json.dumps(out, indent=2) + "\n")
print(json.dumps(out, indent=2))
