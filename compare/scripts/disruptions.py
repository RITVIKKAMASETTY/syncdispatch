"""Disruption table: clustered peak, 40 riders, 5 seeds.

    python scripts/disruptions.py                      # no disruption
    python scripts/disruptions.py rain
    python scripts/disruptions.py rain,riders,stockout

"in window" = orders placed while a disruption was active.
"""
import statistics as st
import sys

import _path  # noqa: F401
from hs.runner import run
from hs.scenario import ScenarioConfig

kinds = [k for k in (sys.argv[1].split(",") if len(sys.argv) > 1 else []) if k]
agg = {}
for seed in range(1, 6):
    r = run(ScenarioConfig(seed=seed, riders=40, disruptions=[{"type": k} for k in kinds]))
    created = {o["id"]: o for o in r["orders"]}
    win = [(d["t0"], d["t1"]) for d in r["disruptions"]] or [(0, 3600)]
    t0, t1 = min(a for a, _ in win), max(b for _, b in win)
    for p in ("TRADITIONAL", "HYPERSPEED"):
        k = r["policies"][p]["kpis"]
        recs = [x for x in r["policies"][p]["orders"].values()
                if t0 <= created[x["id"]]["created_t"] < t1 and x["delivered_t"]]
        dur = st.mean((x["delivered_t"] - created[x["id"]]["created_t"]) / 60 for x in recs)
        ot = 100 * sum(x["delivered_t"] <= created[x["id"]]["promised_t"] for x in recs) / len(recs)
        eta = st.mean(abs(x["delivered_t"] - x["eta_pred_t"]) / 60 for x in recs if x["eta_pred_t"])
        agg.setdefault(p, []).append((k["avgDeliveryMin"], k["onTimeRate"], dur, ot, eta,
                                      k["completeOrderRate"], k["costPerOrder"]))
    if seed == 1:
        print("routing", r["assumptions"]["routing"], r["assumptions"].get("rainRouting"))
name = ",".join(kinds) or "none"
for p, rows in agg.items():
    m = [round(st.mean(x[i] for x in rows), 1) for i in range(7)]
    print(f"{name:22} {p:11} all: {m[0]} min ot {m[1]}% | in window: {m[2]} min ot {m[3]}% "
          f"etaErr {m[4]} | complete {m[5]} cost {m[6]}")
