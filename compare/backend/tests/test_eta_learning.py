import numpy as np

from hs import eta_learning as L
from hs.engine import HYPERSPEED, Env
from hs.routing import Router
from hs.engine import scenario_points
from hs.scenario import ScenarioConfig, build_scenario

FEAT_RANGES = {"base_s": (400, 1500), "wait_s": (0, 600), "ready_s": (100, 500), "travel_s": (200, 900),
               "queue": (0, 5), "awaiting": (0, 6), "units": (1, 12), "idle_riders": (0, 15),
               "busy_riders": (5, 40), "busy_left_s": (0, 900), "awaiting_all": (0, 15), "load_ratio": (0, 0.6),
               "recent10": (5, 30), "dist_km": (0.5, 5), "fifo_wait_s": (0, 600), "rain_next_hour_s": (0, 0),
               "offline_riders": (0, 0)}


def _days(n_before=7, n_after=21, rows=120, shift_s=200, seed=1):
    """Fake deliveries: true time = the shipped model's estimate (+ noise), then shift_s more after the change."""
    rng = np.random.default_rng(seed)
    v1 = L.base_model()
    days = []
    for d in range(n_before + n_after):
        X = np.column_stack([rng.uniform(*FEAT_RANGES[f], rows) for f in L.eta_model.FEATURES])
        changed = d >= n_before
        y = v1.predict(X) + rng.normal(0, 60, rows) + (shift_s * (X[:, L.eta_model.FEATURES.index("dist_km")] / 2.5) if changed else 0)
        days.append({"X": X, "y": y, "zones": ["Z6" if i % 4 == 0 else "Z1" for i in range(rows)], "changed": changed})
    return days


def test_learning_beats_frozen_after_a_change_and_alarm_fires_soon():
    r = L.replay(_days())
    s = r["summary"]["last2Weeks"]
    assert s["learningMae"] < s["frozenMae"] * 0.8
    assert s["learningLate"] <= s["frozenLate"]
    assert r["summary"]["promotions"] >= 1
    assert r["changeDay"] == 8 and 8 <= r["alarmDay"] <= 10


def test_no_change_means_no_alarm():
    r = L.replay(_days(shift_s=0))
    assert r["alarmDay"] is None
    assert abs(r["summary"]["last2Weeks"]["learningMae"] - r["summary"]["last2Weeks"]["frozenMae"]) < 0.3


def test_challenger_must_beat_champion_on_held_back_days():
    v1 = L.base_model()
    X = _days(1, 0)[0]["X"]
    y = v1.predict(X)

    class Worse:
        def predict(self, X):
            return v1.predict(X) + 120
    assert L.decide(v1, Worse(), X, y)["promoted"] is False
    assert L.decide(Worse(), v1, X, y)["promoted"] is True


def test_world_change_slows_real_trips_but_not_the_plan():
    cfg = dict(seed=5, order_count=40, riders=20)
    a, b = build_scenario(ScenarioConfig(**cfg)), build_scenario(ScenarioConfig(**cfg, world_change=L.CHANGE))
    ra = Env(a, HYPERSPEED, Router(scenario_points(a))).run()["orders"]
    rb = Env(b, HYPERSPEED, Router(scenario_points(b))).run()["orders"]
    first = min(ra, key=lambda k: a.orders[[o["id"] for o in a.orders].index(k)]["created_t"])
    assert ra[first]["eta_pred_t"] == rb[first]["eta_pred_t"]      # the first ETA can't know yet
    late = lambda rs: np.mean([r["delivered_t"] for r in rs.values() if r["delivered_t"]])
    assert late(rb) > late(ra)
