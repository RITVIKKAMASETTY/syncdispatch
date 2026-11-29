#!/usr/bin/env python3
"""HyperSpeed Step 5 models. Cross-platform; re-runs itself inside the project venv.

  python3 scripts/ml.py export [--estimate]  ETA training data: P4 runs on train/validation/test seeds -> data/ml/runs
                                             (--estimate: run ONE day, report time and disk, generate nothing else)
  python3 scripts/ml.py train-demand         historical average + LightGBM (Poisson, if installed); fixed selection rule
  python3 scripts/ml.py train-eta            formula vs store x condition average vs LightGBM (L1, if installed)
  python3 scripts/ml.py evaluate             held-out TEST days (180-199) for the selected models, opened once
  python3 scripts/ml.py verify               manifests and checksums of saved models; refuses mismatches

Step 6 (ruleset v2): add --v2 to every command. Config sim/ml-config-v2.json (ml-2), seeds train 200-259, validation
260-279, test 280-299 (all 13 v2 scenario types, seed mod 13), ETA data from the proposed policy P6, models in
data/ml/models-v2 (the Step 5 models stay untouched). `evaluate --v2` reports old (ml-1) and new (ml-2) ETA models
on the SAME test days, by scenario.

Demand data need no simulation (attempt times and places come from the tapes). Seeds: train 100-159, validation
160-179, test 180-199 (scenario by seed mod 5). 200-299 and 3000-3009 / 4000-4009 are reserved and refused.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve() and VPY.exists() and not os.environ.get("HS_SIM_NO_REEXEC"):
    os.execv(str(VPY), [str(VPY), __file__, *sys.argv[1:]])
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

V2 = "--v2" in sys.argv
if V2:  # must be set before any app.ml import (module-level paths)
    os.environ["HS_ML_CONFIG"] = str(ROOT / "sim" / "ml-config-v2.json")
    os.environ["HS_ML_MODELS_DIR"] = str(ROOT / "data" / "ml" / "models-v2")
RUNS = ROOT / "data" / "ml" / ("runs-v2" if V2 else "runs")
REPORTS = ROOT / "data" / "ml" / ("reports-v2" if V2 else "reports")
POLICY = "P6" if V2 else "smart"


def _scen(seed: int) -> str:
    from app.ml.common import scenario_for, scenario_for_v2
    return scenario_for_v2(seed) if V2 else scenario_for(seed)


def _tapes(seeds: list[int]):
    from app.sim.runner import frozen_roster
    from app.sim.tape import build_tape
    from app.sim.world import build_world, load_config
    cfg, sha = load_config()
    w = build_world()
    if V2:
        from app.sim.runner_v2 import load_rules_v2
        from app.sim.tape_v2 import build_tape_v2
        rules, _ = load_rules_v2()
        return [build_tape_v2(cfg, sha, rules, _scen(s), s, frozen_roster(), w) for s in seeds]
    return [build_tape(cfg, sha, _scen(s), s, frozen_roster(), w) for s in seeds]


def _run(a):
    seed, policy = a
    if V2:
        from app.sim.runner_v2 import run_one_v2
        r = run_one_v2(_scen(seed), seed, policy, None, out_root=RUNS, allow_training=True)
    else:
        from app.sim.runner import run_one
        r = run_one(_scen(seed), seed, policy, None, out_root=RUNS, allow_training=True)
    return seed, r["dir"], r["manifest"]["wall_seconds"], r["audit"]["valid"]


def cmd_export():
    from app.ml.common import load_ml_config, seeds
    cfg, _ = load_ml_config()
    todo = [(s, POLICY) for split in ("train", "validation", "test") for s in seeds(cfg, split)]
    done = {int(p.name.split("-s")[1].split("-")[0]) for p in RUNS.glob("*/training/eta_training.csv")
            for p in [p.parent.parent]} if RUNS.exists() else set()
    todo = [x for x in todo if x[0] not in done] if "--resume" in sys.argv else todo
    if "--estimate" in sys.argv:
        t0 = time.time()
        seed, d, wall, valid = _run(todo[0])
        size = sum(f.stat().st_size for f in Path(d).rglob("*") if f.is_file())
        print(f"one day: {wall:.0f} s simulated-day time, {size / 1e6:.1f} MB; all {len(todo)} days: about "
              f"{len(todo) * wall / 4 / 60:.0f} min with 4 workers and {len(todo) * size / 1e9:.2f} GB")
        return
    with ProcessPoolExecutor(int(os.environ.get("ML_JOBS", 4))) as ex:
        for seed, d, wall, valid in ex.map(_run, todo):
            print(f"seed {seed}: {wall:.0f} s, audit {'valid' if valid else 'INVALID'} -> {Path(d).name}", flush=True)


def cmd_train_demand():
    import numpy as np
    from app.ml import demand as D
    from app.ml.common import Grid, load_ml_config, save_model, seeds
    from app.sim.tape import hhmm
    from app.sim.world import build_world, load_config
    cfg, cfg_sha = load_ml_config()
    scfg, _ = load_config()
    w = build_world()
    grid = Grid(w.bbox, cfg["grid"]["cell_m"])
    xy = {p["id"]: (p["lat"], p["lng"]) for p in w.points}
    cells = sorted({grid.cell(lat, lng) for lat, lng in xy.values()})
    t0, t1 = hhmm(scfg["day"]["open"]), hhmm(scfg["day"]["close"]) - 1800
    days = {sp: [D.DayIndex.build(t, grid, xy) for t in _tapes(seeds(cfg, sp))] for sp in ("train", "validation")}
    hist = D.HistoricalAverage().fit(days["train"], cells, t0, t1)
    man = {"features": D.FEATURES, "ml_config_version": cfg["ml_config_version"], "ml_config_sha256": cfg_sha,
           "train_seeds": seeds(cfg, "train"), "cells": len(cells), "grid_m": cfg["grid"]["cell_m"]}
    save_model("demand-average", hist.dumps(), {**man, "model": "historical_average"})
    Xv, Yv, mv = D.rows(days["validation"], grid, cells, hist, cfg["rain_forecast"], t0, t1)
    surge = ("S2", "S3", "S4", "S5") + (("S8", "S9", "S10", "S11", "S12", "S14") if V2 else ())
    sw = {s: (hhmm(scfg["scenarios"]["S2"]["surge_from"]), hhmm(scfg["scenarios"]["S2"]["surge_to"])) for s in surge}
    k = cfg["demand"]["top_k"]
    avg_pred = Xv[:, [D.FEATURES.index("hist_h1"), D.FEATURES.index("hist_h2")]]
    rep = {"selection_rule": cfg["demand"]["selection_rule"], "validation_seeds": seeds(cfg, "validation"),
           "historical_average": D.metrics(avg_pred, Yv, mv, k, sw)}
    choice = "historical_average"
    if D.lightgbm_available():
        Xt, Yt, _ = D.rows(days["train"], grid, cells, hist, cfg["rain_forecast"], t0, t1, step=900)
        models = D.fit_lightgbm(Xt, Yt, cfg["demand"]["lightgbm"])
        pv = np.stack([m.predict(Xv, num_threads=1) for m in models], axis=1)
        rep["lightgbm"] = D.metrics(pv, Yv, mv, k, sw)
        save_model("demand-lightgbm", D.dump_lgb(models), {**man, "model": "lightgbm", "params": cfg["demand"]["lightgbm"]})
        better = all(rep["lightgbm"][f"h{h}_all"]["mae"] < rep["historical_average"][f"h{h}_all"]["mae"] for h in (1, 2))
        choice = "lightgbm" if better else "historical_average"
    else:
        rep["lightgbm"] = "not installed: not a candidate (historical average used)"
    rep["selected"] = choice
    from app.ml.common import MODELS_DIR
    (MODELS_DIR / "demand-selected.json").write_text(json.dumps({"model": choice}, indent=1))
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "demand-selection.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({"selected": choice, "validation_h1_all": {m: rep[m]["h1_all"] for m in ("historical_average", "lightgbm")
                                                                 if isinstance(rep[m], dict)}}, indent=1))


def _eta_files(split: str) -> list[Path]:
    from app.ml.common import load_ml_config, seeds
    cfg, _ = load_ml_config()
    out = []
    pre = "v2-" if V2 else ""
    for s in seeds(cfg, split):
        out += sorted(RUNS.glob(f"{pre}{_scen(s)}-s{s}-{POLICY}-r300-*/training/eta_training.csv"))
    return out


def cmd_train_eta():
    from app.ml import eta
    from app.ml.common import load_ml_config
    cfg, _ = load_ml_config()
    tr, va = _eta_files("train"), _eta_files("validation")
    if not tr or not va:
        raise SystemExit("no ETA training data: run `python3 scripts/ml.py export` first")
    rep = eta.train(tr, va, cfg)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "eta-selection.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


def cmd_evaluate():
    """Held-out test days, opened once the model choice is fixed: ETA errors by period, demand metrics."""
    import numpy as np
    from app.ml import eta
    te = _eta_files("test")
    X, y, meta = eta.read_rows(te)
    m = eta.EtaModel.load()
    models = {"selected": m}
    if V2:  # the Step 5 model (ml-1) on the SAME v2 test days
        from app.ml.common import MODELS_DIR_V1
        models["old_ml1"] = eta.EtaModel.load(MODELS_DIR_V1, "ml-1")

    def errs_for(mm):
        out = []
        for xv, yv, mt in zip(X, y, meta):
            f = dict(zip(eta.FEATURES, xv))
            f.update({"store": mt["store"], "condition": mt["condition"], **{k: f[k] for k in eta.NUM}})
            out.append((float(yv - mm.correction(f)), mt))
        return out
    rows = errs_for(m)
    def summ(errs):
        a = np.abs(np.asarray(errs)) if errs else np.asarray([np.nan])
        return {"n": len(errs), "mae_s": float(a.mean()), "median_s": float(np.median(a)), "p90_s": float(np.percentile(a, 90)),
                "bias_s": float(np.mean(errs)) if errs else None, "within_2min": float((a <= 120).mean()),
                "within_5min": float((a <= 300).mean()), "target_mae_below_2min": bool(a.mean() < 120)}
    scs = ("S1", "S2", "S3", "S4", "S5") + (("S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14") if V2 else ())
    per = {"all": summ([e for e, _ in rows])}
    for sc in scs:
        per[sc] = summ([e for e, mt in rows if mt["scenario"] == sc])
    extra = {}
    if V2:
        old = errs_for(models["old_ml1"])
        extra["old_vs_new_mae_s"] = {sc: {"old_ml1": summ([e for e, mt in old if sc == "all" or mt["scenario"] == sc])["mae_s"],
                                          "new_ml2": per[sc]["mae_s"]} for sc in ("all",) + scs}
        extra["old_model_kind"] = models["old_ml1"].kind
    rep = {"eta_model": m.kind, "test_files": len(te), "eta": per, **extra,
           "note": "orders not delivered have no completion and are reported in the run KPIs, never removed"}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "test-evaluation.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


def cmd_verify():
    from app.ml import demand as D
    from app.ml import eta
    from app.ml.common import MODELS_DIR, load_ml_config, load_model
    cfg, _ = load_ml_config()
    for name, feats in (("demand-average", D.FEATURES), ("demand-lightgbm", D.FEATURES), ("eta-average", eta.FEATURES),
                        ("eta-lightgbm", eta.FEATURES)):
        if not (MODELS_DIR / name).exists():
            print(f"{name}: not trained")
            continue
        try:
            b, man = load_model(name, {"features": feats, "ml_config_version": cfg["ml_config_version"]})
            print(f"{name}: OK ({len(b) / 1e6:.2f} MB, sha {man['model_sha256'][:12]})")
        except ValueError as e:
            print(f"{name}: REFUSED - {e}")


def main():
    cmds = {"export": cmd_export, "train-demand": cmd_train_demand, "train-eta": cmd_train_eta, "evaluate": cmd_evaluate,
            "verify": cmd_verify}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print(__doc__)
        return
    cmds[sys.argv[1]]()


if __name__ == "__main__":
    main()
