"""Step 5 customer ETA (display only): final ETA = frozen formula ETA + predicted correction.

The capacity ETA (frozen formula / quote) still drives acceptance, the 30-minute rule and dispatch; this model only
changes the ETA shown to the customer. Turning it on or off leaves orders, assignments, movements and outcomes
identical (it writes nothing the simulation reads).

Target: actual completion - first formula ETA (seconds). Inputs: only what is known when the ETA is shown (the
features recorded at confirmation, recent errors from COMPLETED work). Candidates: formula alone (correction 0),
average correction by (store, condition) on training days, LightGBM with the L1 objective (if installed). Selection
(fixed before validation, sim/ml-config.json): LightGBM only if its validation MAE beats BOTH simpler methods.
The shown ETA is never below now + handover + the capped planned ride to the customer.
"""
from __future__ import annotations

import csv
import json
import pickle
from pathlib import Path

import numpy as np

from app.ml.common import MODELS_DIR, load_ml_config, load_model, save_model

NUM = ["hour", "lines", "units", "planned_travel_s", "distance_m", "queue_len", "pickers", "idle_riders",
       "waiting_orders", "capacity_load", "quoted_eta_s", "first_eta_s", "soon_free_riders", "picking_now",
       "recent_pick_err_s", "recent_leg_ratio"]
COND = ["DRY", "LIGHT", "HEAVY"]
STORES = ["S1", "S2", "S3"]
FEATURES = NUM + [f"cond_{c}" for c in COND] + [f"store_{s}" for s in STORES]


def vector(f: dict) -> list[float]:
    """ONE function builds inputs for training AND prediction."""
    v = [float(f.get(k)) if f.get(k) not in (None, "") else float("nan") for k in NUM]
    v += [1.0 if f.get("condition") == c else 0.0 for c in COND]
    v += [1.0 if f.get("store") == s else 0.0 for s in STORES]
    return v


def read_rows(csv_files: list[Path]) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    X, y, meta = [], [], []
    for f in csv_files:
        with open(f) as h:
            for r in csv.DictReader(h):
                if r["target_outcome"] != "DELIVERED" or r.get("first_eta_s") in (None, ""):
                    continue
                X.append(vector(r))
                y.append(float(r["target_delivery_s"]) - float(r["first_eta_s"]))
                meta.append({"seed": int(r["tape_seed"]), "scenario": r["scenario"], "store": r["store"],
                             "condition": r["condition"], "hour": int(r["hour"])})
    return np.asarray(X, dtype=np.float32), np.asarray(y, dtype=np.float32), meta


class AverageCorrection:
    name = "store_condition_average"

    def fit(self, y, meta):
        acc: dict = {}
        for v, m in zip(y, meta):
            acc.setdefault((m["store"], m["condition"]), []).append(float(v))
        self.table = {k: float(np.median(v)) if len(v) < 30 else float(np.mean(v)) for k, v in acc.items()}
        self.overall = float(np.mean(y)) if len(y) else 0.0
        return self

    def predict_one(self, f: dict) -> float:
        return self.table.get((f.get("store"), f.get("condition")), self.overall)


class EtaModel:
    """Loaded at run start; manifest-checked. Falls back to the formula (correction 0) on any problem."""

    def __init__(self, kind: str, avg: AverageCorrection | None, booster=None):
        self.kind, self.avg, self.booster = kind, avg, booster
        self.fallbacks = 0

    @classmethod
    def load(cls, models_dir: Path | None = None, ml_config_version: str | None = None) -> "EtaModel":
        cfg, _ = load_ml_config()
        if ml_config_version:
            cfg = {**cfg, "ml_config_version": ml_config_version}
        md = models_dir or MODELS_DIR
        sel = md / "eta-selected.json"
        kind = json.loads(sel.read_text())["model"] if sel.exists() else "formula"
        try:
            if kind == "store_condition_average":
                b, _ = load_model("eta-average", {"features": FEATURES, "ml_config_version": cfg["ml_config_version"]}, md)
                return cls(kind, pickle.loads(b))
            if kind == "lightgbm":
                import lightgbm as lgb
                b, _ = load_model("eta-lightgbm", {"features": FEATURES, "ml_config_version": cfg["ml_config_version"]}, md)
                return cls(kind, None, lgb.Booster(model_str=b.decode()))
        except Exception:
            pass
        return cls("formula", None)

    def correction(self, f: dict) -> float:
        try:
            if self.kind == "lightgbm":
                return float(self.booster.predict(np.asarray([vector(f)], dtype=np.float32), num_threads=1)[0])
            if self.kind == "store_condition_average":
                return self.avg.predict_one(f)
        except Exception:
            self.fallbacks += 1
        return 0.0

    def customer_eta(self, f: dict, now: float, formula_eta: float, handover_s: float, ride_s: float) -> float:
        return max(formula_eta + self.correction(f), now + handover_s + ride_s)  # never physically impossible


def train(train_files, val_files, cfg: dict) -> dict:
    """Fit candidates on training days, choose by the fixed rule on validation days, save with manifests."""
    Xt, yt, mt = read_rows(train_files)
    Xv, yv, mv = read_rows(val_files)
    avg = AverageCorrection().fit(yt, mt)
    rep = {"rows_train": int(len(yt)), "rows_val": int(len(yv)),
           "val_mae_formula_s": float(np.abs(yv).mean()) if len(yv) else None,
           "val_mae_average_s": float(np.abs(yv - np.asarray([avg.predict_one({"store": m["store"], "condition": m["condition"]})
                                                               for m in mv])).mean()) if len(yv) else None}
    man = {"features": FEATURES, "ml_config_version": cfg["ml_config_version"], "train_files": [str(f) for f in train_files]}
    save_model("eta-average", pickle.dumps(avg), {**man, "model": "store_condition_average"})
    choice = "store_condition_average" if rep["val_mae_average_s"] < rep["val_mae_formula_s"] else "formula"
    try:
        import lightgbm as lgb
        from app.ml.demand import lgb_params
        p, rounds = lgb_params(cfg["eta"]["lightgbm"])
        m = lgb.train(p, lgb.Dataset(Xt, yt), num_boost_round=rounds)
        rep["val_mae_lightgbm_s"] = float(np.abs(yv - m.predict(Xv, num_threads=1)).mean())
        rep["lightgbm_version"] = lgb.__version__
        save_model("eta-lightgbm", m.model_to_string().encode(), {**man, "model": "lightgbm",
                                                                   "params": cfg["eta"]["lightgbm"]})
        if rep["val_mae_lightgbm_s"] < min(rep["val_mae_formula_s"], rep["val_mae_average_s"]):
            choice = "lightgbm"
    except ImportError:
        rep["val_mae_lightgbm_s"] = None
        rep["lightgbm"] = "not installed: LightGBM was not a candidate"
    rep["selected"] = choice
    (MODELS_DIR / "eta-selected.json").write_text(json.dumps({"model": choice, "report": rep}, indent=1))
    return rep
