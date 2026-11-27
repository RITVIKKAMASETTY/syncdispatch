"""Step 3 required test 7: capacity boundaries at 70 % and 85 %, the 30-minute quote and feasibility (pure rule)."""
from __future__ import annotations

import pytest

from app.domain.capacity import CapacityOutcome as O
from app.domain.capacity import CapacityRules, NewTrip, RiderWindow, clip, decide, earliest_feasible

W = 1800.0
TRAVEL = lambda frm, to: 0.0 if frm == to else 300.0  # noqa: E731


def riders(n=2):
    return [RiderWindow(f"R{i}", ((0.0, 7200.0),), 0.0, 7200.0, "S1") for i in range(n)]  # 2 x 1800 s available


def trip(to_cust=300.0, pick=120.0):
    return NewTrip("S1", pick, to_cust, 60.0, 300.0, "S1")


@pytest.mark.parametrize("committed,new,expect", [
    (0.70 * 3600 - 600, 600, O.ACCEPT),             # exactly 70 % -> accept
    (0.70 * 3600 - 600 + 1, 600, O.ACCEPT_WARNING),  # just above 70 % -> accept with warning
    (0.85 * 3600 - 600, 600, O.ACCEPT_WARNING),      # exactly 85 % -> still accepted (warning)
    (0.85 * 3600 - 600 + 1, 600, O.REFUSED_CAPACITY),  # just above 85 % -> refused
])
def test_load_thresholds(committed, new, expect):
    r = decide(CapacityRules(), riders(), committed, trip(), new, TRAVEL)
    assert r.outcome == expect, (r.load, r.reasons)


def test_only_minutes_inside_the_window_count():
    assert clip(-100, 500, W) == 500 and clip(1700, 4000, W) == 100 and clip(1900, 2000, W) == 0
    far = [RiderWindow("R0", ((1500.0, 9000.0),), 0.0, 9000.0, "S1")]  # starts 25 min from now
    r = decide(CapacityRules(), far, 0.0, trip(), 3000.0, TRAVEL)
    assert r.available_s == 300.0 and r.new_trip_s == 1800.0  # new trip clipped to the window


def test_quoted_eta_limit_30_minutes():
    one = [RiderWindow("R0", ((0.0, 9000.0),), 0.0, 9000.0, "S1")]
    ok = decide(CapacityRules(), one, 0.0, trip(to_cust=1800 - 120 - 60), 60.0, TRAVEL)
    assert ok.quoted_eta_s == pytest.approx(1800.0) and ok.outcome == O.ACCEPT  # exactly 30 min -> accepted
    late = decide(CapacityRules(), one, 0.0, trip(to_cust=1800 - 120 - 60 + 1), 60.0, TRAVEL)
    assert late.outcome == O.REFUSED_CAPACITY and "quoted_eta_over_limit" in late.reasons


def test_feasibility_after_committed_work_and_queue():
    busy = [RiderWindow("R0", ((0.0, 9000.0),), 1200.0, 9000.0, "S2")]  # free in 20 min, at another store
    rid, eta = earliest_feasible(busy, trip(), TRAVEL)
    assert rid == "R0" and eta == pytest.approx(1200 + 300 + 300 + 60)  # need not be free now
    q = [trip()]  # an accepted order still waiting is served first
    rid, eta2 = earliest_feasible(busy, trip(), TRAVEL, q)
    assert eta2 > eta
    limited = [RiderWindow("R0", ((0.0, 9000.0),), 0.0, 900.0, "S1")]  # safety limit in 15 min
    r = decide(CapacityRules(), limited, 0.0, trip(), 600.0, TRAVEL)
    assert r.outcome == O.REFUSED_CAPACITY and "no_safe_feasible_trip" in r.reasons
    nodata = [RiderWindow("R0", ((0.0, 9000.0),), 0.0, 9000.0, "S9")]
    assert earliest_feasible(nodata, trip(), lambda f, t: None)[0] is None  # no road data: fail closed


def test_stress_bypass_accepts_but_is_labelled():
    r = decide(CapacityRules(stress_bypass=True), riders(1), 99999.0, trip(), 600.0, TRAVEL)
    assert r.outcome == O.ACCEPT and "load_over_limit" in r.reasons
