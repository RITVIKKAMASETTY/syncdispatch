"""Step 3 required tests 8, 9, 10, 11 and 12."""
from __future__ import annotations

import copy

import pytest

from app.sim.audit import audit
from app.sim.metrics import kpis
from app.sim.runner import run_one
from tests.sim.simkit import run_engine, small_config, tape_for


@pytest.fixture(scope="module")
def rainy():
    """Small S3 day: surge, heavy rain 19:15-20:15, short planned breaks so breaks really happen."""
    cfg = small_config(450)
    for t in cfg["riders"]["shift_templates"]:
        t[3] = [45, 60, 75, 90]
    tape = tape_for("S3", 11, 40, cfg)
    return tape, run_engine(tape, cfg), cfg


def ev(e, typ):
    return [(t, d) for t, _, k, d in e.events if k == typ]


# ---------------------------------------------------------------- 8. shift ends, breaks, return legs, rain, cleanup

def test_8_return_legs_after_every_delivery(rainy):
    tape, e, _ = rainy
    delivered = ev(e, "DELIVER")
    returns = {d["order"] for _, d in ev(e, "LEG_START") if d["kind"] == "return"}
    assert delivered and {d["order"] for _, d in delivered} == returns
    status = [d for _, d in ev(e, "RIDER_STATUS")]
    assert all(s["to"] == "IDLE" and s["point"] in e.stores for s in status if s["why"] == "arrived_at_store")


def test_8_breaks_are_full_and_never_receive_offers(rainy):
    _, e, _ = rainy
    starts = {(d["rider"]): t for t, d in ev(e, "RIDER_STATUS") if d["to"] == "ON_BREAK"}
    ends = [(t, d["rider"]) for t, d in ev(e, "RIDER_STATUS") if d["frm"] == "ON_BREAK" and d["to"] == "IDLE"]
    assert ends, "expected breaks with short planned break times"
    breaks = [(d["rider"], t) for t, d in ev(e, "RIDER_STATUS") if d["to"] == "ON_BREAK"]
    for rider, t0 in breaks:
        t1 = next((t for t, r in ends if r == rider and t > t0), None)
        if t1 is not None:
            assert t1 - t0 >= 1800 - 1e-6  # a required break cannot end early
    assert starts
    assert audit(e.events)["by_check"].get("offer_during_break", 0) == 0


def test_8_no_trip_planned_to_cross_a_scheduled_shift_end(rainy):
    tape, e, _ = rainy
    end = {r.id: r.shift_end for r in tape.riders}
    for t, d in ev(e, "OFFER"):
        assert t + d["cautious_s"] <= end[d["rider"]] + 1e-6


def test_8_rain_uses_rain_data_and_never_speeds_up_a_leg(rainy):
    _, e, _ = rainy
    heavy = [d for _, d in ev(e, "LEG_START") if d["condition"] == "HEAVY"]
    assert heavy and all(d["profile"] == "rain" for d in heavy)  # never dry data for heavy rain
    starts = {(d["rider"], d["order"], d["kind"]): (t, d) for t, d in ev(e, "LEG_START")}
    replans = ev(e, "LEG_REPLAN")
    assert replans, "a leg in progress when heavy rain began should be re-planned"
    for t, d in replans:
        t0, s = starts[(d["rider"], d["order"], d["kind"])]
        old_remaining = (1 - d["fraction_done"]) * s["actual_s"]
        assert d["remaining_s"] >= old_remaining - 1e-6  # stricter condition never shortens the leg


def test_8_overnight_cleanup(rainy):
    tape, e, _ = rainy
    assert all(t < tape.close_s for t, _ in ev(e, "ORDER_ATTEMPT"))  # no new demand after closing
    assert all(o.outcome is not None for o in e.orders.values())  # finished, or reported UNFINISHED
    started = {d["rider"] for _, d in ev(e, "SHIFT_START")}
    ended = {d["rider"] for _, d in ev(e, "SHIFT_END")} | {d["rider"] for _, d in ev(e, "RIDER_UNFINISHED")}
    assert started == ended


# ---------------------------------------------------------------- 9. the auditor catches injected violations

def _inject(events, typ, data, t=None, before=None):
    out = copy.deepcopy(events)
    seq = max(x[1] for x in out) + 1
    tt = t if t is not None else out[-2][0]
    out.insert(before if before is not None else len(out) - 1, [tt, seq, typ, data])
    return out


def test_9_auditor_catches_each_injected_violation(rainy):
    _, e, _ = rainy
    base = [list(x) for x in e.events]
    assert audit(base)["valid"], audit(base)["examples"][:3]
    leg = next(d for _, d in ev(e, "LEG_START"))
    offer_t, offer = ev(e, "OFFER")[5]
    collect = next(d for _, d in ev(e, "COLLECT"))
    attempt = next(d for _, d in ev(e, "ORDER_ATTEMPT"))
    rider = offer["rider"]
    cases = {
        "speed": _inject(base, "LEG_START", {**leg, "planned_s": 1.0}),
        "rider_double_assignment": _inject(base, "OFFER", {**offer, "order": "X-NEW"}, t=offer_t,
                                           before=next(i for i, x in enumerate(base) if x[2] == "OFFER" and x[3] == offer) + 1),
        "order_double_assignment": _inject(base, "OFFER", {**offer, "rider": "SR999"}, t=offer_t,
                                           before=next(i for i, x in enumerate(base) if x[2] == "OFFER" and x[3] == offer) + 1),
        "double_sold": _inject(base, "COLLECT", collect),
        "order_outcome_count": [x for x in base if not (x[2] in ("ORDER_FINAL", "DELIVER", "ORDER_UNFINISHED")
                                                        and x[3].get("order") == attempt["order"])],
        "invalid_rider_transition": _inject(base, "RIDER_STATUS", {"rider": rider, "frm": "OFF_DUTY", "to": "BUSY",
                                                                   "why": "x", "point": "S1", "work_s": 0, "shift_s": 0}),
        "negative_stock": _inject(base, "COLLECT", {"order": "Z-NEW", "rider": rider, "store": "S1",
                                                    "lines": {"SKU-0001": 10 ** 6}, "assignment": "A-Z"}),
        "continuous_work": _inject(_inject(base, "RIDER_STATUS", {"rider": "SRX", "frm": "OFF_DUTY", "to": "IDLE", "why": "x",
                                                                  "point": "S1", "work_s": 0, "shift_s": 0}, t=0.0, before=2),
                                   "RIDER_STATUS", {"rider": "SRX", "frm": "IDLE", "to": "OFF_DUTY", "why": "x", "point": "S1",
                                                    "work_s": 0, "shift_s": 0}, t=5 * 3600.0, before=3),
    }
    for check, events in cases.items():
        res = audit(events)
        assert not res["valid"] and check in res["by_check"], (check, res["by_check"])
    # offer during a break
    brk = next((t, d["rider"]) for t, d in ev(e, "RIDER_STATUS") if d["to"] == "ON_BREAK")
    i = next(i for i, x in enumerate(base) if x[2] == "RIDER_STATUS" and x[0] == brk[0] and x[3]["rider"] == brk[1])
    res = audit(_inject(base, "OFFER", {**offer, "rider": brk[1], "order": "Y-NEW"}, t=brk[0], before=i + 1))
    assert "offer_during_break" in res["by_check"]


# ---------------------------------------------------------------- 10. every attempt and every unit accounted for

def test_10_every_attempt_and_unit_accounted(rainy):
    tape, e, _ = rainy
    assert len(e.orders) == len(tape.orders)
    finals = {}
    for _, _, typ, d in e.events:
        if typ in ("ORDER_FINAL", "DELIVER", "ORDER_UNFINISHED"):
            finals.setdefault(d["order"], []).append(typ)
    assert all(len(finals.get(o.id, [])) == 1 for o in tape.orders)
    init = sum(sum(v.values()) for v in tape.initial_stock.values())
    restocked = sum(d["qty"] for _, d in ev(e, "RESTOCK"))
    consumed = sum(sum(d["lines"].values()) for _, d in ev(e, "COLLECT"))
    tot = e.stock.totals()
    assert init + restocked - consumed == tot["on_hand"]
    unfinished_reserved = sum(sum(o.basket.values()) for o in e.orders.values()
                              if o.outcome == "UNFINISHED" and o.collected_t is None and o.store)
    assert tot["reserved"] == unfinished_reserved
    assert consumed == sum(sum(o.basket.values()) for o in e.orders.values() if o.collected_t is not None)


# ---------------------------------------------------------------- 11. KPIs match a tiny hand-calculated scenario

def test_11_kpis_match_hand_calculation():
    cfg = small_config()
    cfg["metrics"].update({"service_window_s": 900, "sensitivity_windows_s": [600, 1200], "rider_pay_per_hour_inr": 100,
                           "travel_cost_per_km_inr": 2, "picker_pay_per_hour_inr": 50, "extra_rider_cost_per_hour_inr": 0})
    orders = [  # attempt t, outcome, delivered_t, first_eta_t
        {"id": "a", "t": 0, "outcome": "DELIVERED", "delivered_t": 600, "first_eta_t": 660, "stock_available": True,
         "confirm_t": 0, "offer_t": 60},
        {"id": "b", "t": 100, "outcome": "DELIVERED", "delivered_t": 1300, "first_eta_t": 1000, "stock_available": True,
         "confirm_t": 100, "offer_t": 400},
        {"id": "c", "t": 200, "outcome": "REFUSED_CAPACITY", "delivered_t": None, "first_eta_t": None, "stock_available": True},
        {"id": "d", "t": 300, "outcome": "REFUSED_STOCK", "delivered_t": None, "first_eta_t": None, "stock_available": False},
    ]
    riders = [{"id": "r1", "absent": False, "shift_start": 0, "shift_end": 7200, "on_t": 0, "off_t": 7200, "km": 10.0,
               "trips": 2, "time": {"to_store": 600, "wait": 300, "delivery": 900, "handover": 120, "return": 600, "break": 1800}},
              {"id": "r2", "absent": True, "shift_start": 0, "shift_end": 7200, "on_t": None, "off_t": None, "km": 0,
               "trips": 0, "time": {"to_store": 0, "wait": 0, "delivery": 0, "handover": 0, "return": 0, "break": 0}}]
    lat = [{"compute_s": 0.001, "queue_s": 0.0}, {"compute_s": 0.002, "queue_s": 2.5}]
    k = kpis(orders, riders, [], lat, cfg, picker_hours=4.0, safety_violations=0)
    assert k["on_time_success"] == pytest.approx(1 / 4)  # only 'a' within 15 min, over ALL 4 attempts
    # 10 min: only 'a' (600 s); 20 min: 'a' and 'b' (exactly 1,200 s counts as within the window)
    assert k["on_time_sensitivity"] == {"600": pytest.approx(1 / 4), "1200": pytest.approx(2 / 4)}
    assert k["delivery_time_s"]["mean"] == pytest.approx((600 + 1200) / 2)
    assert k["eta_error_mean_abs_s"] == pytest.approx((60 + 300) / 2)
    assert (k["accepted"], k["refused_capacity"], k["refused_stock"], k["unfinished"]) == (2, 1, 1, 0)
    assert k["paid_rider_hours"] == pytest.approx(2.0)  # absent rider unpaid; paid time includes break and idle
    assert k["orders_per_rider_hour"] == pytest.approx(1.0)
    assert k["utilisation"] == pytest.approx((600 + 300 + 900 + 120) / (7200 - 1800))
    assert k["return_travel_share"] == pytest.approx(600 / 5400)
    assert k["stock_availability"] == pytest.approx(3 / 4)
    assert k["cost_per_delivered_inr"] == pytest.approx((100 * 2 + 2 * 10 + 50 * 4) / 2)
    assert k["wait_for_rider_s"]["mean"] == pytest.approx((60 + 300) / 2)
    assert k["dispatch_latency_s"]["max"] == pytest.approx(2.502) and k["dispatch_latency_s"]["share_under_2s"] == 0.5
    assert kpis([], [], [], [], cfg, 0, None)["on_time_success"] is None  # undefined -> unavailable, not zero


# ---------------------------------------------------------------- 12. S6: >= 500 active orders, latency measured

def test_12_s6_stress_reaches_500_active_orders_and_reports_latency():
    r = run_one("S6", 1, "baseline", None, save=False)
    m, k = r["manifest"], r["kpis"]
    assert m["stress_bypass_capacity"] is True
    assert m["max_active_orders"] >= 500, m["max_active_orders"]
    lat = k["dispatch_latency_s"]
    assert lat["decisions"] > 0 and None not in (lat["p95"], lat["p99"], lat["max"], lat["share_under_2s"])
    print(f"S6: max active {m['max_active_orders']}, latency p95 {lat['p95'] * 1000:.1f} ms, p99 {lat['p99'] * 1000:.1f} ms, "
          f"max {lat['max'] * 1000:.1f} ms, under 2 s {lat['share_under_2s'] * 100:.2f}%, audit valid {r['audit']['valid']}, "
          f"wall {m['wall_seconds']} s")
