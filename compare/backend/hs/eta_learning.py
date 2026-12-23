"""Keep the ETA model accurate as real deliveries come in.

Every delivered order gives one row: the ETA features known at checkout (the same 17 the model
uses) and the minutes it actually took. Once a week:

1. Train a challenger: start from the current model and add trees fitted to what it got wrong on
   the last 4 weeks of delivered orders (recent days count more), so it keeps what it knew and
   learns what changed. 2 days pick the number of new trees.
2. Hold back the last 2 days: neither model has trained on them. Promote the challenger only if
   its error on those days is at least 3% lower than the current model's.
3. Between retrains, watch how far off the ETAs are on average (actual minus shown). Raise an
   alarm when that is more than 1.5 minutes over 3 days: the model has a blind spot.

The ETA only changes what the customer is shown; dispatch never reads it. So the deliveries are
the same whichever model is live, and one set of simulated days can score every model fairly.

Demo (`scripts/eta_learning.py`): 1 normal week, then the real world changes in a way the map and
the formula don't know (CHANGE), then 6 more weeks. One simulated hour per day.
"""
from __future__ import annotations

import random

import lightgbm as lgb
import numpy as np

from . import eta_model
from .scenario import ScenarioConfig

CHANGE = {"road_slowdown": 1.2, "door_extra_s": {"Z6": 180}}
CHANGE_TEXT = ["Road works: every trip takes 20% longer than the map says.",
               "New gated apartment towers in zone Z6 (around Ulsoor): 3 more minutes to reach the door."]
WEEKS_BEFORE, WEEKS_AFTER, DAYS_PER_WEEK = 1, 6, 7
SEED0 = 6000                      # days use seeds 6000+, apart from training (100-279) and demos
WINDOW_DAYS = 28                  # train on the last 4 weeks of deliveries
HALF_LIFE_DAYS = 7                # a delivery from a week ago counts half as much as today's
VALID_DAYS = 2                    # picks how many new trees to add
HOLDOUT_DAYS = 2                  # never trained on; used to decide promotion
MIN_GAIN = 0.03                   # challenger must be at least 3% better
ALARM_MIN, ALARM_DAYS = 1.5, 3    # alarm: ETAs off by 1.5+ min on average over 3 days
LATE_S = 300                      # "late" = more than 5 minutes after the ETA shown
PARAMS = {"objective": "l1", "learning_rate": 0.1, "num_leaves": 15, "min_data_in_leaf": 30,
          "feature_fraction": 0.9, "seed": 7, "verbose": -1, "deterministic": True, "num_threads": 1}


def day_config(seed: int) -> ScenarioConfig:
    """An ordinary evening hour: normal or peak demand, staffed for it, rain on some days."""
    rng = random.Random(seed)
    orders = rng.choice([100, 120, 150])
    cfg = ScenarioConfig(seed=seed, demand=rng.choice(["normal", "peak"]), distribution=rng.choice(["balanced", "clustered"]),
                         order_count=orders, riders=int(orders * rng.uniform(0.33, 0.42)))
    if rng.random() < 0.2:
        a = rng.uniform(0, 30)
        cfg.disruptions = [{"type": "rain", "start_min": round(a), "end_min": round(a + rng.uniform(20, 40))}]
    return cfg


def base_model() -> lgb.Booster:
    return lgb.Booster(model_file=str(eta_model.MODEL_PATH))


def predict(model: lgb.Booster, X: np.ndarray) -> np.ndarray:
    """Predicted seconds from checkout to delivery."""
    return model.predict(X)


def mae_min(pred: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean(np.abs(pred - y))) / 60


def train_challenger(champion, X: np.ndarray, y: np.ndarray, w: np.ndarray, Xv: np.ndarray, yv: np.ndarray):
    """Continue boosting from the champion on recent deliveries (weights w favour recent days);
    Xv/yv (the days before the hold-back) pick the number of new trees."""
    dtr = lgb.Dataset(X, y, weight=w, feature_name=eta_model.FEATURES, init_score=predict(champion, X), free_raw_data=False)
    dva = lgb.Dataset(Xv, yv, reference=dtr, init_score=predict(champion, Xv))
    extra = lgb.train(PARAMS, dtr, 400, valid_sets=[dva], callbacks=[lgb.early_stopping(40, verbose=False)])
    return _Stacked(champion, extra), extra.best_iteration


class _Stacked:
    """Champion plus correction trees; predicts like a Booster."""
    def __init__(self, first, extra):
        self.first, self.extra = first, extra
        self.n = extra.best_iteration or extra.num_trees()

    def predict(self, X):
        return self.first.predict(X) + self.extra.predict(X, num_iteration=self.n)

    def num_trees(self) -> int:
        return (self.first.num_trees() if hasattr(self.first, "num_trees") else 0) + self.n


def decide(champion, challenger, Xh: np.ndarray, yh: np.ndarray) -> dict:
    a, b = mae_min(predict(champion, Xh), yh), mae_min(predict(challenger, Xh), yh)
    return {"championMae": round(a, 2), "challengerMae": round(b, 2), "promoted": b <= a * (1 - MIN_GAIN)}


def replay(days: list[dict]) -> dict:
    """days: [{"X", "y", "zones", "changed"}] in order. Scores the frozen model and the learning
    loop day by day and returns the report the page shows."""
    v1 = base_model()
    champion, version = v1, 1
    versions = [{"version": 1, "trainedOn": "Simulator history (before going live)", "rows": None,
                 "afterDay": None, "promoted": True, "championMae": None, "challengerMae": None, "newTrees": None}]
    out = []
    alarm_on = None
    for d, day in enumerate(days):
        X, y = day["X"], day["y"]
        pf, pl = predict(v1, X), predict(champion, X)
        row = {"day": d + 1, "week": d // DAYS_PER_WEEK, "changed": day["changed"], "orders": len(y),
               "frozenMae": round(mae_min(pf, y), 2), "learningMae": round(mae_min(pl, y), 2),
               "frozenLate": round(float(np.mean(y - pf > LATE_S)) * 100, 1),
               "learningLate": round(float(np.mean(y - pl > LATE_S)) * 100, 1),
               "frozenBias": round(float(np.mean(y - pf)) / 60, 2),
               "learningBias": round(float(np.mean(y - pl)) / 60, 2),
               "version": version, "alarm": False, "retrained": False}
        recent = [r["learningBias"] for r in out[-(ALARM_DAYS - 1):]] + [row["learningBias"]]
        if len(recent) == ALARM_DAYS and abs(np.mean(recent)) > ALARM_MIN:
            row["alarm"] = True
            if alarm_on is None:
                alarm_on = d + 1
        out.append(row)
        # weekly retrain, once there has been at least one week since the change
        if (d + 1) % DAYS_PER_WEEK == 0 and d + 1 > WEEKS_BEFORE * DAYS_PER_WEEK:
            end = d + 1                                  # days[:end] are known
            lo = max(0, end - WINDOW_DAYS)
            cut_v, cut_h = end - HOLDOUT_DAYS - VALID_DAYS, end - HOLDOUT_DAYS
            tr, va, ho = days[lo:cut_v], days[cut_v:cut_h], days[cut_h:end]
            stack = lambda part, k: np.vstack([x[k] for x in part]) if k == "X" else np.concatenate([x[k] for x in part])
            Xt, yt = stack(tr, "X"), stack(tr, "y")
            wt = np.concatenate([np.full(len(x["y"]), 0.5 ** ((end - 1 - (lo + i)) / HALF_LIFE_DAYS)) for i, x in enumerate(tr)])
            challenger, trees = train_challenger(champion, Xt, yt, wt, stack(va, "X"), stack(va, "y"))
            res = decide(champion, challenger, stack(ho, "X"), stack(ho, "y"))
            versions.append({"version": len(versions) + 1, "trainedOn": f"Days {lo + 1}–{cut_h}",
                             "rows": int(len(yt)), "afterDay": d + 1, "newTrees": trees, **res})
            row["retrained"] = True
            if res["promoted"]:
                champion, version = challenger, len(versions)

    def window(rows, key):
        return round(float(np.mean([r[key] for r in rows])), 2)
    change_day = next((r["day"] for r in out if r["changed"]), None)
    last2 = out[-2 * DAYS_PER_WEEK:]
    zone = _zone_split(days[-2 * DAYS_PER_WEEK:], v1, champion)
    return {
        "change": CHANGE, "changeText": CHANGE_TEXT, "changeDay": change_day, "alarmDay": alarm_on,
        "days": out, "versions": versions, "byZoneLast2Weeks": zone,
        "summary": {
            "before": {"mae": window([r for r in out if not r["changed"]], "frozenMae")},
            "last2Weeks": {k: window(last2, k) for k in ("frozenMae", "learningMae", "frozenLate", "learningLate",
                                                         "frozenBias", "learningBias")},
            "orders": int(sum(r["orders"] for r in out)),
            "promotions": sum(1 for v in versions[1:] if v["promoted"]),
        },
        "rules": {"windowDays": WINDOW_DAYS, "halfLifeDays": HALF_LIFE_DAYS, "holdoutDays": HOLDOUT_DAYS,
                  "minGainPct": MIN_GAIN * 100, "alarmMin": ALARM_MIN, "alarmDays": ALARM_DAYS, "lateMin": LATE_S / 60},
    }


def _zone_split(days, frozen, learned) -> list[dict]:
    X = np.vstack([d["X"] for d in days])
    y = np.concatenate([d["y"] for d in days])
    z = np.concatenate([np.array(d["zones"]) for d in days])
    door = set(CHANGE["door_extra_s"])
    out = []
    for name, m in ((f"Zone {', '.join(sorted(door))} (door change)", np.isin(z, list(door))),
                    ("Other zones", ~np.isin(z, list(door)))):
        if m.any():
            out.append({"zone": name, "orders": int(m.sum()),
                        "frozenMae": round(mae_min(predict(frozen, X[m]), y[m]), 2),
                        "learningMae": round(mae_min(predict(learned, X[m]), y[m]), 2)})
    return out
