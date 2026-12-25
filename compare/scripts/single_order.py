"""Your single order: 30 random pins, each with its own random seed, as checkout does
("Rush near you", 3 items, 40 riders).

    python scripts/single_order.py
    python scripts/single_order.py rain,riders
"""
import random
import statistics as st
import sys

import _path  # noqa: F401
import hs.scenario as S
from hs.engine import HYPERSPEED, TRADITIONAL, simulate, scenario_points
from hs.routing import Router
from hs.scenario import ScenarioConfig, build_scenario

kinds = [k for k in (sys.argv[1].split(",") if len(sys.argv) > 1 else []) if k]
rng = random.Random(7)
gaps = []
for la, lo in rng.sample(S.service_points(), 30):
    sc = build_scenario(ScenarioConfig(
        seed=rng.randrange(1_000_000), order_count=100, riders=40, local_rush=0.5,
        disruptions=[{"type": k} for k in kinds],
        customer_order={"items": [{"sku": "DY01", "qty": 2}, {"sku": "BK01", "qty": 1}, {"sku": "SN01", "qty": 1}],
                        "lat": la, "lng": lo}))
    rt = Router(scenario_points(sc))
    res = {p: simulate(sc, p, rt)["orders"]["YOU-001"] for p in (TRADITIONAL, HYPERSPEED)}
    gaps.append(((res[TRADITIONAL]["delivered_t"] or 1e9) - (res[HYPERSPEED]["delivered_t"] or 1e9)) / 60)
print(",".join(kinds) or "none", "| HS faster", sum(x > 0.5 for x in gaps), "tie", sum(abs(x) <= 0.5 for x in gaps),
      "slower", sum(x < -0.5 for x in gaps), "| median gain", round(st.median(gaps), 1),
      "min | worst", round(min(gaps), 1), "min")
