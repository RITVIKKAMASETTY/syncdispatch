"""Train the HyperSpeed ETA model (LightGBM) on simulated history.

Seeds: train 100-219, validation 220-249, test 250-279 (never used for demos).
About 60% of runs get random disruptions (rain, rider shortage, stock-out, in random windows)
and some get a neighbourhood rush, so the model sees the conditions the app can create.
Target: minutes from order placement to delivery. Features: the formula estimate
and its parts, all known at checkout time. The model only changes the ETA shown
to customers; it does not change any dispatch decision, so training on the
simulator's output has no feedback loop.

Run:  python -m hs.train_eta
"""
from __future__ import annotations

import json
import random

import lightgbm as lgb
import numpy as np

from . import eta_model
from .engine import HYPERSPEED, Env, WeatherRouter, rain_windows, scenario_points
from .routing import RAIN_MAX_KMH, RAIN_OSRM_URL, Router, osrm_available
from .scenario import _POINTS, ScenarioConfig, build_scenario

DEMANDS = ("normal", "peak", "surge")
DISTS = ("balanced", "clustered")


def random_disruptions(rng: random.Random) -> list[dict]:
    if rng.random() < 0.4:
        return []
    kinds = [k for k in ("rain", "riders", "stockout") if rng.random() < 0.5] or [rng.choice(["rain", "riders", "stockout"])]
    out = []
    for k in kinds:
        a = rng.uniform(0, 40)
        out.append({"type": k, "start_min": round(a), "end_min": round(a + rng.uniform(15, 45))})
    return out


def training_config(seed: int) -> ScenarioConfig:
    """Random load and disruptions from the seed, so the model sees what the app can create."""
    rng = random.Random(seed)
    cfg = ScenarioConfig(seed=seed, demand=rng.choice(DEMANDS), distribution=rng.choice(DISTS),
                         order_count=rng.choice([60, 100, 150]), riders=rng.choice([20, 30, 30, 40]))
    cfg.disruptions = random_disruptions(rng)
    if rng.random() < 0.3:   # neighbourhood rush around a random customer point, like checkout
        lat, lng = rng.choice(_POINTS)
        cfg.customer_order = {"items": [{"sku": "DY01", "qty": 1}], "lat": lat, "lng": lng}
        cfg.local_rush = 0.5
    return cfg


def run_rows(seed: int, world_change: dict | None = None, cfg: ScenarioConfig | None = None) -> tuple[list, list, list, bool]:
    """One simulated hour: ETA features at checkout and actual seconds to delivery for every
    delivered HyperSpeed order."""
    cfg = cfg or training_config(seed)
    cfg.world_change = world_change
    scen = build_scenario(cfg)
    created = {o["id"]: o["created_t"] for o in scen.orders}
    zone = {o["id"]: o["zone"] for o in scen.orders}
    # same routing as the app: OSRM road times, and the rain network inside rain windows
    router = Router(scenario_points(scen))
    if rain_windows(scen):
        rain = (Router(scenario_points(scen), url=RAIN_OSRM_URL, max_kmh=RAIN_MAX_KMH)
                if router.mode == "osrm" and osrm_available(RAIN_OSRM_URL) else None)
        router = WeatherRouter(router, rain, rain_windows(scen))
    res = Env(scen, HYPERSPEED, router).run()
    xs, ys, zones = [], [], []
    for r in res["orders"].values():
        if r["status"] != "DELIVERED" or "eta_feats" not in r:
            continue
        f = r["eta_feats"]
        xs.append([f[k] for k in eta_model.FEATURES])
        ys.append(r["delivered_t"] - created[r["id"]])
        zones.append(zone[r["id"]])
    return xs, ys, zones, bool(cfg.disruptions)


def collect(seeds) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    xs, ys, dis = [], [], []
    for seed in seeds:
        x, y, _, d = run_rows(seed)
        xs += x
        ys += y
        dis += [d] * len(y)
    xs = np.array(xs)
    return xs, np.array(ys), xs[:, eta_model.FEATURES.index("base_s")], np.array(dis)


def main():
    eta_model.ENABLED = False   # collect with the formula estimate only
    Xtr, ytr, _, _ = collect(range(100, 220))
    Xva, yva, _, _ = collect(range(220, 250))
    Xte, yte, bte, dte = collect(range(250, 280))
    params = {"objective": "l1", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 40,
              "feature_fraction": 0.9, "seed": 7, "verbose": -1, "deterministic": True, "num_threads": 1}
    dtr = lgb.Dataset(Xtr, ytr, feature_name=eta_model.FEATURES)
    dva = lgb.Dataset(Xva, yva, reference=dtr)
    model = lgb.train(params, dtr, 2000, valid_sets=[dva], callbacks=[lgb.early_stopping(100, verbose=False)])
    pred = model.predict(Xte, num_iteration=model.best_iteration)
    # error by fleet load at checkout (orders waiting for a rider per rider)
    li = eta_model.FEATURES.index("load_ratio")
    by_load = {}
    for name, lo, hi in (("light (<0.2)", 0, 0.2), ("busy (0.2-0.6)", 0.2, 0.6), ("overloaded (>0.6)", 0.6, 99)):
        m = (Xte[:, li] >= lo) & (Xte[:, li] < hi)
        if m.any():
            by_load[name] = {"rows": int(m.sum()), "maeMin": round(float(np.mean(np.abs(pred[m] - yte[m]))) / 60, 2)}
    report = {
        "rows": {"train": len(ytr), "validation": len(yva), "test": len(yte)},
        "testMaeMin": {"formula": round(float(np.mean(np.abs(bte - yte))) / 60, 2),
                       "lightgbm": round(float(np.mean(np.abs(pred - yte))) / 60, 2)},
        "bestIteration": model.best_iteration,
        "features": eta_model.FEATURES,
        "seeds": {"train": "100-219", "validation": "220-249", "test": "250-279"},
        "testMaeByLoad": by_load,
        "testMaeDisruption": {name: {"rows": int(m.sum()),
                                     "formula": round(float(np.mean(np.abs(bte[m] - yte[m]))) / 60, 2),
                                     "lightgbm": round(float(np.mean(np.abs(pred[m] - yte[m]))) / 60, 2)}
                              for name, m in (("none", ~dte), ("disrupted", dte)) if m.any()},
    }
    eta_model.MODEL_PATH.parent.mkdir(exist_ok=True)
    model.save_model(str(eta_model.MODEL_PATH), num_iteration=model.best_iteration)
    (eta_model.MODEL_PATH.parent / "eta_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
