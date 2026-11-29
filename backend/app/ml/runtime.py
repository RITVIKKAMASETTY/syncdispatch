"""Step 5 forecaster used by BOTH the benchmark engine and the live forecast service (same input code as training).

Loads the selected demand model (manifest-checked); falls back to the historical average if LightGBM is missing or the
model fails. Area -> store shares: the share of each cell's delivery points whose nearest store (by road) is that
store (documented simplification: current stock is not modelled here; stock risk is a separate alert).
"""
from __future__ import annotations

import json

import numpy as np

from app.ml import demand as D
from app.ml.common import MODELS_DIR, Grid, load_ml_config, load_model
from app.sim.world import build_world


class Forecaster:
    def __init__(self, kind: str = "selected"):
        self.cfg, self.cfg_sha = load_ml_config()
        w = build_world()
        self.grid = Grid(w.bbox, self.cfg["grid"]["cell_m"])
        self.point_xy = {p["id"]: (p["lat"], p["lng"]) for p in w.points}
        share: dict = {}
        for p in w.points:
            c = self.grid.cell(p["lat"], p["lng"])
            share.setdefault(c, {}).setdefault(w.store_of_point[p["id"]], 0)
            share[c][w.store_of_point[p["id"]]] += 1
        self.cell_store_share = {c: {s: n / sum(v.values()) for s, n in v.items()} for c, v in share.items()}
        self.cells = sorted(self.cell_store_share)
        payload, man = load_model("demand-average", {"features": D.FEATURES, "ml_config_version": self.cfg["ml_config_version"]})
        self.hist = D.HistoricalAverage.loads(payload)
        self.source, self.lgb = "historical_average", None
        sel = MODELS_DIR / "demand-selected.json"
        choice = kind if kind != "selected" else (json.loads(sel.read_text())["model"] if sel.exists() else "historical_average")
        if choice == "lightgbm" and D.lightgbm_available():
            try:
                b, _ = load_model("demand-lightgbm", {"features": D.FEATURES, "ml_config_version": self.cfg["ml_config_version"]})
                self.lgb, self.source = D.load_lgb(b), "lightgbm"
            except Exception:
                self.lgb, self.source = None, "historical_average (lightgbm failed to load)"

    def predict_cells(self, day: "D.DayIndex", t: float) -> dict:
        X = np.asarray([D.features(day, self.grid, c, t, self.hist, self.cfg["rain_forecast"]) for c in self.cells],
                       dtype=np.float32)
        if self.lgb is not None:
            try:
                p = self.lgb[0].predict(X, num_threads=1)
                return {c: float(v) for c, v in zip(self.cells, p)}
            except Exception:
                self.source = "historical_average (lightgbm failed)"
        return {c: float(x[FEAT_H1]) for c, x in zip(self.cells, X)}

    def store_pickups(self, day, t: float) -> dict:
        return D.store_pickups(self.predict_cells(day, t), self.cell_store_share)


FEAT_H1 = D.FEATURES.index("hist_h1")


class LiveDay(D.DayIndex):
    """A DayIndex grown from attempts as they happen (only the past is ever in it)."""

    def __init__(self, tape, grid: Grid, point_xy: dict):
        super().__init__({}, [], tape)
        self.grid, self.point_xy = grid, point_xy

    def add(self, point_id: str, t: float) -> None:
        lat, lng = self.point_xy[point_id]
        self.times.setdefault(self.grid.cell(lat, lng), []).append(t)
        self.all_times.append(t)
