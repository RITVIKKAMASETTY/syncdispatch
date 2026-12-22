"""Tomorrow's demand per store and hour, and the riders and pickers to cover it.

History: 12 weeks of synthetic orders per store and hour (6:00 to midnight), ending today. The
patterns are put in on purpose (morning and evening peaks, busier weekends, more orders in rain,
slow growth, day-to-day noise); the model has to find them from the numbers alone.

Model: LightGBM with a Poisson objective for the expected orders, plus 10% and 90% quantile models
for a likely range. Features are known the evening before: hour, weekday, store, tomorrow's rain
forecast, the same hour yesterday, a week ago and the 4-week same-weekday average.

Test: the last 2 weeks of history are held back and the model is compared with two simple rules,
"same as last week" and "average of the last 4 same weekdays".

Staffing: riders from a simulator sweep (models/staffing.json, scripts/calibrate_staffing.py):
the fewest riders at which HyperSpeed delivered 85% of orders within 20 minutes, at each volume.
Pickers from measured picking and packing minutes per order.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from .world import STORES

HOURS = list(range(6, 24))
DAYS = 84                      # 12 weeks of history; day DAYS - 1 is today
TEST_DAYS = 14
LAG_DAYS = 28                  # first day with every lag feature
SEED = 2026
RAIN_OPTIONS = {"none": [], "evening": list(range(17, 22)), "all day": HOURS}
STAFFING = json.loads((Path(__file__).resolve().parent.parent / "models" / "staffing.json").read_text())

# City-wide orders in each hour on an ordinary weekday (6:00 ... 23:00); peaks at breakfast and dinner.
_WEEKDAY = [12, 28, 52, 60, 46, 34, 36, 40, 34, 30, 32, 40, 58, 80, 100, 108, 90, 52]
_WEEKEND = [6, 14, 30, 48, 58, 54, 50, 52, 46, 42, 46, 56, 72, 94, 116, 122, 104, 66]
_DOW = [1.00, 0.96, 0.97, 1.00, 1.06, 1.00, 1.00]   # Mon..Sun on top of the weekday/weekend shape
RAIN_UPLIFT = 1.5              # same +50% the simulator's rain disruption adds
GROWTH_PER_DAY = 0.003
FEATURES = ["hour", "dow", "weekend", "store", "rain", "lag1", "lag7", "avg4"]


def _today() -> dt.date:
    return dt.date.today()


def _share() -> dict[str, float]:
    s = STAFFING["storeShare"]
    total = sum(s.values())
    return {k: v / total for k, v in s.items()}


@lru_cache(maxsize=2)
def history(today: dt.date) -> dict:
    """orders[day][store][hour], rain[day][hour] (bool), dates. Deterministic for a given date."""
    rng = np.random.default_rng(SEED)
    share = _share()
    dates = [today - dt.timedelta(days=DAYS - 1 - d) for d in range(DAYS)]
    orders = np.zeros((DAYS, len(STORES), len(HOURS)), dtype=int)
    rain = np.zeros((DAYS, len(HOURS)), dtype=bool)
    for d, date in enumerate(dates):
        if rng.random() < 0.25:                         # about one day in four has a rain spell
            start = int(rng.integers(10, 21))
            length = int(rng.integers(1, 5))
            for h in range(start, min(24, start + length)):
                rain[d, HOURS.index(h)] = True
        dow = date.weekday()
        shape = _WEEKEND if dow >= 5 else _WEEKDAY
        day_mood = rng.normal(1.0, 0.06)                # things no feature explains (a match on TV, a holiday)
        for si, st in enumerate(STORES):
            for hi in range(len(HOURS)):
                mean = shape[hi] * _DOW[dow] * (1 + GROWTH_PER_DAY) ** d * day_mood * share[st["id"]]
                if rain[d, hi]:
                    mean *= RAIN_UPLIFT
                # Poisson with extra spread (gamma-Poisson), as real hourly counts are noisier than Poisson
                orders[d, si, hi] = rng.poisson(rng.gamma(20, mean / 20))
    return {"dates": dates, "orders": orders, "rain": rain}


def _rows(h: dict, day: int, rain_hours: list[bool]) -> list[list[float]]:
    """Feature rows for every store-hour of `day` (which may be tomorrow, one past the history)."""
    o = h["orders"]
    date = h["dates"][-1] + dt.timedelta(days=day - (DAYS - 1))
    dow = date.weekday()
    rows = []
    for si in range(len(STORES)):
        for hi, hour in enumerate(HOURS):
            same_wd = [o[day - 7 * k, si, hi] for k in range(1, 5)]
            rows.append([hour, dow, int(dow >= 5), si, int(rain_hours[hi]), o[day - 1, si, hi], o[day - 7, si, hi], float(np.mean(same_wd))])
    return rows


def _train(X, y, objective: str, alpha: float | None = None):
    import lightgbm as lgb
    params = {"objective": objective, "learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 10,
              "seed": SEED, "deterministic": True, "num_threads": 1, "verbose": -1}
    if alpha is not None:
        params["alpha"] = alpha
    return lgb.train(params, lgb.Dataset(np.array(X, dtype=float), np.array(y, dtype=float),
                                         feature_name=FEATURES, categorical_feature=["store"]), num_boost_round=300)


def _dataset(h: dict, days: range):
    X, y = [], []
    for d in days:
        X += _rows(h, d, list(h["rain"][d]))
        y += list(h["orders"][d].ravel())
    return X, y


@lru_cache(maxsize=2)
def evaluate(today: dt.date) -> dict:
    """Error on the 2 held-back weeks, model against two simple rules (orders per store-hour)."""
    h = history(today)
    split = DAYS - TEST_DAYS
    model = _train(*_dataset(h, range(LAG_DAYS, split)), "poisson")
    X, y = _dataset(h, range(split, DAYS))
    X, y = np.array(X, dtype=float), np.array(y, dtype=float)
    pred = model.predict(X)
    lo, hi = _train(*_dataset(h, range(LAG_DAYS, split)), "quantile", 0.1).predict(X), \
        _train(*_dataset(h, range(LAG_DAYS, split)), "quantile", 0.9).predict(X)
    mae = lambda p: round(float(np.mean(np.abs(p - y))), 2)
    # city total per hour: the number that sizes the rider fleet
    city = lambda v: v.reshape(TEST_DAYS, len(STORES), len(HOURS)).sum(axis=1)
    cy = city(y)
    city_mae = lambda p: round(float(np.mean(np.abs(city(p) - cy))), 1)
    lag7, avg4 = X[:, FEATURES.index("lag7")], X[:, FEATURES.index("avg4")]
    return {
        "testDays": TEST_DAYS, "trainDays": split - LAG_DAYS,
        "storeHourMae": {"model": mae(pred), "sameAsLastWeek": mae(lag7), "fourWeekAverage": mae(avg4)},
        "cityHourMae": {"model": city_mae(pred), "sameAsLastWeek": city_mae(lag7), "fourWeekAverage": city_mae(avg4)},
        "rangeCoverage": round(float(np.mean((y >= np.floor(lo)) & (y <= np.ceil(hi)))) * 100, 1),
    }


@lru_cache(maxsize=2)
def _final_models(today: dt.date):
    h = history(today)
    data = _dataset(h, range(LAG_DAYS, DAYS))
    return _train(*data, "poisson"), _train(*data, "quantile", 0.1), _train(*data, "quantile", 0.9)


def riders_for(city_orders: float, wet: bool = False) -> tuple[int, str]:
    """Fewest riders for the on-time target at this many orders in an hour, on dry or wet roads
    (simulator sweep, linear between measured points), and "ok" or "beyond" (more orders than the
    sweep measured, so the line is extended)."""
    sweep = sorted(STAFFING["sweep"]["rain" if wet else "dry"], key=lambda r: r["ordersPerHour"])
    xs = [0.0] + [r["ordersPerHour"] for r in sweep]
    ys = [0.0] + [r["riders"] for r in sweep]
    if city_orders > xs[-1]:
        slope = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
        return math.ceil(ys[-1] + slope * (city_orders - xs[-1])), "beyond"
    return math.ceil(float(np.interp(city_orders, xs, ys))), "ok"


def rain_limit() -> dict | None:
    """Rain volumes where extra riders stopped helping before the target (on-time reached at best)."""
    short = [r for r in STAFFING["sweep"]["rain"] if not r.get("reachable", True)]
    if not short:
        return None
    return {"bestLow": min(r["onTime"] for r in short), "bestHigh": max(r["onTime"] for r in short),
            "volumes": [r["ordersPerHour"] for r in short]}


def pickers_for(orders: float) -> int:
    return max(1, math.ceil(orders * STAFFING["pickMinPerOrder"] / 60 / STAFFING["pickerUtilisation"]))


def _split(total: int, weights: list[float], floor: int) -> list[int]:
    """Whole riders per store that add up to at least `total`, in proportion to each store's orders."""
    w = np.array(weights) / max(1e-9, sum(weights))
    out = [max(floor, math.floor(total * x)) for x in w]
    rest = sorted(range(len(w)), key=lambda i: -(total * w[i] - math.floor(total * w[i])))
    for i in rest:
        if sum(out) >= total:
            break
        out[i] += 1
    return out


def plan(rain: str = "none", today: dt.date | None = None) -> dict:
    if rain not in RAIN_OPTIONS:
        raise ValueError(f"rain must be one of {list(RAIN_OPTIONS)}")
    today = today or _today()
    h = history(today)
    tomorrow = today + dt.timedelta(days=1)
    rain_hours = [hr in RAIN_OPTIONS[rain] for hr in HOURS]
    X = np.array(_rows(h, DAYS, rain_hours), dtype=float)
    mid, lo, hi = (m.predict(X).reshape(len(STORES), len(HOURS)) for m in _final_models(today))
    lo, hi = np.minimum(lo, mid), np.maximum(hi, mid)
    last_week = h["orders"][DAYS - 7]
    hours = []
    for hi_, hour in enumerate(HOURS):
        # staff for the high end of the likely range: about 9 days in 10 that is enough
        city_hi = float(hi[:, hi_].sum())
        need, note = riders_for(city_hi, rain_hours[hi_])
        riders = _split(need, list(hi[:, hi_]), STAFFING["minRidersPerStore"])
        hours.append({
            "hour": hour, "rain": rain_hours[hi_], "note": note,
            "stores": [{"store": st["id"], "orders": round(float(mid[si, hi_]), 1), "low": round(float(lo[si, hi_]), 1),
                        "high": round(float(hi[si, hi_]), 1), "lastWeek": int(last_week[si, hi_]),
                        "riders": riders[si], "pickers": pickers_for(float(hi[si, hi_]))}
                       for si, st in enumerate(STORES)],
        })
    for x in hours:
        x["orders"] = round(sum(s["orders"] for s in x["stores"]), 1)
        x["high"] = round(sum(s["high"] for s in x["stores"]), 1)
        x["riders"] = sum(s["riders"] for s in x["stores"])
        x["pickers"] = sum(s["pickers"] for s in x["stores"])
    peak = max(hours, key=lambda x: x["orders"])
    return {
        "date": tomorrow.isoformat(), "weekday": tomorrow.strftime("%A"), "rain": rain, "rainOptions": list(RAIN_OPTIONS),
        "stores": [{"id": s["id"], "name": s["name"]} for s in STORES],
        "hours": hours, "peakHour": peak["hour"],
        "totals": {"orders": round(sum(x["orders"] for x in hours)),
                   "riderHours": sum(x["riders"] for x in hours), "pickerHours": sum(x["pickers"] for x in hours),
                   "peakRiders": max(x["riders"] for x in hours)},
        "warnings": {"beyond": [x["hour"] for x in hours if x["note"] == "beyond"],
                     "rainLimit": rain_limit() if any(rain_hours) else None},
        "accuracy": evaluate(today),
        "historyDays": DAYS, "staffing": {"targetOnTime": STAFFING["targetOnTime"], "sweep": STAFFING["sweep"],
                                          "pickMinPerOrder": STAFFING["pickMinPerOrder"]},
    }


def history_csv(today: dt.date | None = None) -> str:
    h = history(today or _today())
    lines = ["date,store,hour,orders,rain"]
    for d, date in enumerate(h["dates"]):
        for si, st in enumerate(STORES):
            for hi, hour in enumerate(HOURS):
                lines.append(f"{date.isoformat()},{st['id']},{hour},{h['orders'][d, si, hi]},{int(h['rain'][d, hi])}")
    return "\n".join(lines) + "\n"
