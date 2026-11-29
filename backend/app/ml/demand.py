"""Step 5 demand hotspot forecast: order ATTEMPTS (refused ones included, so lost demand is not hidden) per ~500 m
cell for the next 15 minutes and the 15 minutes after that, updated every 5 minutes.

Data come from scenario tapes only (attempt times and places are policy-independent), so building them needs no
simulation run. Every input at prediction time t uses attempts with time < t only (see `features`); targets use
[t, t+15 min) and [t+15, t+30 min). Days are split by whole seeds (common.split_of).

Models: HistoricalAverage (training days only) and, when the `lightgbm` package is installed, LightGBM with the
Poisson objective. Selection rule (fixed before validation, sim/ml-config.json): LightGBM only if its validation MAE is
lower than the average at BOTH horizons; otherwise the average. Weekday is not an input: every tape is the same
calendar day, so a weekday input would be fake.
"""
from __future__ import annotations

import bisect
import json
import pickle
from dataclasses import dataclass

import numpy as np

from app.ml.common import SEVER, Grid, condition_at, rain_forecast, weather_of

FEATURES = ["t_hour", "slot", "c_15", "c_30", "c_60", "nb_30", "zone_15", "hist_h1", "hist_h2", "rain_now",
            "rain_fc"]
STEP = 300


@dataclass
class DayIndex:
    """Attempt times per cell for one tape (sorted) - the only demand data the forecast may look at."""
    times: dict  # cell -> sorted list of attempt times
    all_times: list
    tape: object

    @classmethod
    def build(cls, tape, grid: Grid, point_xy: dict) -> "DayIndex":
        times: dict = {}
        for o in tape.orders:
            lat, lng = point_xy[o.point_id]
            times.setdefault(grid.cell(lat, lng), []).append(o.t)
        for v in times.values():
            v.sort()
        return cls(times, sorted(o.t for o in tape.orders), tape)

    def count(self, cell: int, a: float, b: float) -> int:
        v = self.times.get(cell)
        return 0 if not v else bisect.bisect_left(v, b) - bisect.bisect_left(v, a)

    def zone(self, a: float, b: float) -> int:
        return bisect.bisect_left(self.all_times, b) - bisect.bisect_left(self.all_times, a)


class HistoricalAverage:
    """Mean attempts per (cell, 5-minute start, horizon window) over TRAINING days only."""
    name = "historical_average"

    def __init__(self):
        self.sum: dict = {}
        self.days = 0

    def fit(self, days: list[DayIndex], cells: list[int], t0: int, t1: int) -> "HistoricalAverage":
        for d in days:
            self.days += 1
            for c in cells:
                for t in range(t0, t1, STEP):
                    for h, (a, b) in enumerate(((t, t + 900), (t + 900, t + 1800))):
                        k = (c, t // STEP, h)
                        self.sum[k] = self.sum.get(k, 0.0) + d.count(c, a, b)
        return self

    def value(self, cell: int, t: float, h: int) -> float:
        return self.sum.get((cell, int(t // STEP), h), 0.0) / max(1, self.days)

    def dumps(self) -> bytes:
        return pickle.dumps({"sum": self.sum, "days": self.days})

    @classmethod
    def loads(cls, b: bytes) -> "HistoricalAverage":
        m = cls()
        d = pickle.loads(b)
        m.sum, m.days = d["sum"], d["days"]
        return m


def features(d: DayIndex, grid: Grid, cell: int, t: float, hist: HistoricalAverage, rf_cfg: dict) -> list[float]:
    """ONE function builds inputs for training AND prediction. Only attempts before t are read."""
    nb = sum(d.count(n, t - 1800, t) for n in grid.neighbours(cell))
    return [t / 3600.0, float(int(t // 900)), d.count(cell, t - 900, t), d.count(cell, t - 1800, t),
            d.count(cell, t - 3600, t), nb, d.zone(t - 900, t), hist.value(cell, t, 0), hist.value(cell, t, 1),
            float(SEVER[condition_at(weather_of(d.tape), t)]),
            float(rain_forecast(d.tape, t, rf_cfg["horizon_s"], rf_cfg["error_rate"]))]


def rows(days: list[DayIndex], grid: Grid, cells: list[int], hist: HistoricalAverage, rf_cfg: dict, t0: int, t1: int,
         step: int = STEP):
    X, Y, meta = [], [], []
    for d in days:
        for t in range(t0, t1, step):
            for c in cells:
                X.append(features(d, grid, c, t, hist, rf_cfg))
                Y.append([d.count(c, t, t + 900), d.count(c, t + 900, t + 1800)])
                meta.append((d.tape.seed, d.tape.scenario, t, c))
    return np.asarray(X, dtype=np.float32), np.asarray(Y, dtype=np.float32), meta


def lightgbm_available() -> bool:
    try:
        import lightgbm  # noqa: F401
        return True
    except ImportError:
        return False


def lgb_params(params: dict) -> tuple[dict, int]:
    """Native LightGBM parameters (no scikit-learn): deterministic, one thread, fixed seed."""
    p = {k: v for k, v in params.items() if k != "n_estimators"}
    return {**p, "verbose": -1}, int(params.get("n_estimators", 100))


def fit_lightgbm(X, Y, params: dict):
    import lightgbm as lgb
    p, rounds = lgb_params(params)
    return [lgb.train(p, lgb.Dataset(X, Y[:, h]), num_boost_round=rounds) for h in range(2)]


def period(meta_row, surge_windows: dict) -> str:
    seed, scen, t, c = meta_row
    if scen == "S3" and 19.25 * 3600 <= t < 20.5 * 3600:
        return "rain"
    a, b = surge_windows.get(scen, (None, None))
    if a is not None and a <= t < b:
        return "surge"
    return "normal"


def metrics(pred: np.ndarray, Y: np.ndarray, meta: list, k: int, surge_windows: dict) -> dict:
    """MAE, total abs error / total orders (WAPE), and top-K hit rate (true top-K cells found in predicted top-K),
    per horizon and per period (normal / surge / rain)."""
    out = {}
    per = np.asarray([period(m, surge_windows) for m in meta])
    keys = np.asarray([(m[0], m[2]) for m in meta])
    for h in range(2):
        for name in ("all", "normal", "surge", "rain"):
            mask = np.ones(len(meta), bool) if name == "all" else per == name
            if not mask.any():
                continue
            e = np.abs(pred[mask, h] - Y[mask, h])
            hits, total = 0, 0
            sub_keys = keys[mask]
            groups: dict = {}
            for i, kk in zip(np.nonzero(mask)[0], map(tuple, sub_keys)):
                groups.setdefault(kk, []).append(i)
            for idx in groups.values():
                idx = np.asarray(idx)
                if Y[idx, h].sum() == 0:
                    continue
                true_top = set(idx[np.argsort(-Y[idx, h], kind="stable")[:k]])
                pred_top = set(idx[np.argsort(-pred[idx, h], kind="stable")[:k]])
                hits += len(true_top & pred_top)
                total += min(k, len(idx))
            out[f"h{h + 1}_{name}"] = {"mae": float(e.mean()), "wape": float(e.sum() / max(1.0, Y[mask, h].sum())),
                                       f"top{k}_hit": hits / total if total else None, "rows": int(mask.sum())}
    return out


def store_pickups(cell_pred: dict, cell_store_share: dict) -> dict:
    """Areas -> stores: expected pickups per store = sum over cells of forecast x share of that cell's orders the store
    serves (estimated on training days, which already reflect typical stock). Riders collect at stores."""
    out: dict = {}
    for c, v in cell_pred.items():
        for s, share in cell_store_share.get(c, {}).items():
            out[s] = out.get(s, 0.0) + v * share
    return out


def stock_alerts(expected_orders: float, sku_share: dict, units_per_order: dict, unreserved: dict,
                 safety_units: int = 2) -> list[dict]:
    """Warn when expected demand before the next restock exceeds unreserved stock minus a safety buffer (warning only)."""
    alerts = []
    for sku, share in sku_share.items():
        need = expected_orders * share * units_per_order.get(sku, 1.0)
        have = unreserved.get(sku, 0)
        if need > have - safety_units:
            alerts.append({"sku": sku, "expected_units": round(need, 1), "unreserved": have})
    return sorted(alerts, key=lambda a: (a["unreserved"] - a["expected_units"], a["sku"]))


def dump_lgb(models) -> bytes:
    return json.dumps([m.model_to_string() for m in models]).encode()


def load_lgb(b: bytes):
    import lightgbm as lgb
    return [lgb.Booster(model_str=s) for s in json.loads(b)]
