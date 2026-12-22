import datetime as dt

import numpy as np
import pytest

from hs import stock as S
from hs.scenario import ScenarioConfig, basket_weights, build_scenario
from hs.world import PRODUCTS

DAY = dt.date(2026, 12, 22)


def test_each_stores_mix_beats_one_list_and_last_week():
    acc = S.evaluate(DAY)["unitMae"]
    assert acc["model"] < acc["oneList"] < acc["sameAsLastWeek"]


def test_allocate_uses_exact_capacity_and_keeps_every_item():
    demand = np.array([30.0, 5.0, 0.5, 12.0])
    out = S.allocate(demand, 60)
    assert out.sum() == 60 and (out >= S.MIN_UNITS).all()
    assert out[0] > out[3] > out[1]


def test_plan_keeps_shelf_space_and_cuts_expected_shortage():
    p = S.plan("none", DAY)
    for st in p["stores"]:
        assert sum(i["plan"] for i in st["items"]) == st["units"]
        assert sum(i["current"] for i in st["items"]) == st["units"]
        assert st["shortPlan"] <= st["shortNow"] + 1e-6
    assert p["shortPlan"] < p["shortNow"]
    inv = S.inventory(p, "plan")
    assert set(inv) == {"S1", "S2", "S3"} and all(len(v) == len(PRODUCTS) for v in inv.values())


def test_local_tastes_change_baskets_and_inventory_is_used():
    w1, w2 = basket_weights("S1"), basket_weights("S2")
    assert not np.allclose(w1, w2)
    inv = S.inventory(S.plan("none", DAY), "plan")
    scen = build_scenario(ScenarioConfig(seed=7, local_tastes=True, inventory=inv))
    assert scen.inventory == inv
    with pytest.raises(ValueError):
        build_scenario(ScenarioConfig(seed=7, inventory={"S1": {}}))


def test_default_scenario_is_unchanged_by_the_new_options():
    a = build_scenario(ScenarioConfig(seed=11))
    b = build_scenario(ScenarioConfig(seed=11, local_tastes=False, inventory=None))
    assert [o["items"] for o in a.orders] == [o["items"] for o in b.orders]
