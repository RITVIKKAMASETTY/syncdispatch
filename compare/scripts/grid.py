"""Fleet results table: both systems over 2 layouts x 3 demand levels, 5 seeds each.

    python scripts/grid.py            # 40 riders (default)
    python scripts/grid.py 30         # stress test

Needs OSRM on :5121 for road times (as in the app); otherwise falls back to straight lines.
"""
import sys

import _path  # noqa: F401
from hs.runner import run
from hs.scenario import ScenarioConfig

riders = int(sys.argv[1]) if len(sys.argv) > 1 else 40
KEYS = ("avgDeliveryMin", "onTimeRate", "costPerOrder", "etaMaeMin", "completeOrderRate")
for dist in ("clustered", "balanced"):
    for dem in ("normal", "peak", "surge"):
        rows = []
        for seed in range(1, 6):
            r = run(ScenarioConfig(seed=seed, distribution=dist, demand=dem, riders=riders))
            t, h = r["policies"]["TRADITIONAL"]["kpis"], r["policies"]["HYPERSPEED"]["kpis"]
            rows.append([t[k] for k in KEYS] + [h[k] for k in KEYS])
        a = [round(sum(x[i] for x in rows) / len(rows), 1) for i in range(10)]
        print(f"{dist:9} {dem:6} time {a[0]}->{a[5]} ({(a[0] - a[5]) / a[0] * 100:.0f}%)  ontime {a[1]}->{a[6]}  "
              f"cost {a[2]}->{a[7]}  etaMAE {a[3]}->{a[8]}  complete {a[4]}->{a[9]}")
