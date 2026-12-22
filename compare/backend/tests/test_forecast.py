import datetime as dt

import pytest

from hs import forecast as F
from hs.scenario import ScenarioConfig, build_scenario

DAY = dt.date(2026, 12, 22)


def test_history_is_repeatable_and_rain_adds_orders():
    a, b = F.history(DAY), F.history(DAY)
    assert (a["orders"] == b["orders"]).all()
    rain = a["orders"].sum(axis=1)[a["rain"]].mean()
    dry = a["orders"].sum(axis=1)[~a["rain"]].mean()
    assert rain > dry


def test_model_beats_both_simple_rules_on_held_back_weeks():
    acc = F.evaluate(DAY)
    for scale in ("storeHourMae", "cityHourMae"):
        m = acc[scale]
        assert m["model"] < m["sameAsLastWeek"] and m["model"] < m["fourWeekAverage"]
    assert 70 <= acc["rangeCoverage"] <= 95          # the 10-90% range should hold about 8 in 10


def test_plan_covers_every_hour_and_store_and_rain_raises_staff():
    dry, wet = F.plan("none", DAY), F.plan("evening", DAY)
    assert [h["hour"] for h in dry["hours"]] == F.HOURS
    for h in dry["hours"]:
        assert h["riders"] == sum(s["riders"] for s in h["stores"])
        assert all(s["riders"] >= F.STAFFING["minRidersPerStore"] and s["pickers"] >= 1 for s in h["stores"])
        assert all(s["low"] <= s["orders"] <= s["high"] for s in h["stores"])
    at = lambda p, hr: next(h for h in p["hours"] if h["hour"] == hr)
    assert at(wet, 19)["orders"] > at(dry, 19)["orders"] and at(wet, 19)["riders"] > at(dry, 19)["riders"]
    assert at(wet, 9)["orders"] == at(dry, 9)["orders"]     # no rain in the morning: same forecast


def test_more_orders_never_need_fewer_riders():
    for wet in (False, True):
        need = [F.riders_for(n, wet)[0] for n in range(0, 260, 10)]
        assert need == sorted(need)


def test_riders_and_pickers_by_store_reach_the_scenario():
    scen = build_scenario(ScenarioConfig(seed=1, order_count=20, riders=9, riders_by_store={"S1": 2, "S2": 5, "S3": 2},
                                         pickers_by_store={"S2": 7}))
    homes = [r["home"] for r in scen.riders]
    assert (homes.count("S1"), homes.count("S2"), homes.count("S3")) == (2, 5, 2)
    assert {s["id"]: s["pickers"] for s in scen.stores} == {"S1": 4, "S2": 7, "S3": 4}
    with pytest.raises(ValueError):
        build_scenario(ScenarioConfig(seed=1, order_count=5, riders=9, riders_by_store={"S1": 2}))


def test_more_orders_than_measured_are_flagged():
    top = max(r["ordersPerHour"] for r in F.STAFFING["sweep"]["rain"])
    assert F.riders_for(top - 5, wet=True)[1] == "ok"
    assert F.riders_for(top + 10, wet=True)[1] == "beyond"
    assert F.plan("none", DAY)["warnings"]["rainLimit"] is None
