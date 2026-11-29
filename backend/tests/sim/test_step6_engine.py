"""Step 6 benchmark engine under ruleset v2 (required tests 1, 4, 6, 8, 9, 10, 12, 14, 15, 16 - simulator level).
Small days (same code paths as full runs; only the demand is smaller)."""
from __future__ import annotations

import copy
from functools import lru_cache

import pytest

from app.config import get_settings
from app.services.context import limits_from, rules_from
from app.sim.audit import audit
from app.sim.engine import make_engine_config
from app.sim.engine_v2 import EngineV2, V2Stock
from app.sim.policies import POLICIES
from app.sim.runner_v2 import _final_records, load_rules_v2
from app.sim.tape import build_tape
from app.sim.tape_v2 import build_tape_v2
from app.sim.world import map_inputs
from tests.sim.simkit import small_config, world


@lru_cache
def _points():
    reg, _ = map_inputs()
    return {pid: (reg.get(pid).lat, reg.get(pid).lng) for pid in reg.ids}


def tape2(scenario, seed=1, roster=60, attempts=400):
    rules, _ = load_rules_v2()
    return build_tape_v2(small_config(attempts), "test-config", rules, scenario, seed, roster, world())


def run2(tape, policy="baseline", attempts=400):
    rules, _ = load_rules_v2()
    cfg = small_config(attempts)
    s = get_settings()
    _, matrix = map_inputs()
    from dataclasses import replace
    ec = make_engine_config(cfg, limits_from(s), rules_from(s))
    ec = replace(ec, limits=replace(ec.limits, max_orders_per_trip=2))
    if policy == "baseline":
        pol, proposed = POLICIES["baseline"](), False
    else:
        from app.sim.smart_policy import SmartDispatchPolicy, load_smart_config
        pol, proposed = SmartDispatchPolicy(load_smart_config(), name="P6"), True
    products = {p["sku"]: p["category"] for p in world().products}
    e = EngineV2(tape, ec, matrix, pol, rules, _points(), proposed, proposed, products)
    e.run()
    return e


def evs(e, typ):
    return [(t, d) for t, _, ty, d in e.events if ty == typ]


# ---------------------------------------------------------------- 1. v1 is untouched
def test_1_v1_tapes_do_not_change_under_v2():
    t1 = build_tape(small_config(), "test-config", "S3", 1, 60, world())
    t2 = tape2("S3")
    assert t1.version == "tape-1" and (t1.notes or {}).get("ruleset") is None
    assert [o.id for o in t1.orders] == [o.id for o in t2.orders]  # v2 adds events, never changes v1 orders
    assert build_tape(small_config(), "test-config", "S3", 1, 60, world()).sha256 == t1.sha256


# ---------------------------------------------------------------- 14. repeatable; outside events policy-independent
def test_14_same_tape_identical_results_and_outside_events_independent_of_policy():
    t = tape2("S12")
    a, b = run2(t), run2(copy.deepcopy(t))
    assert a.events == b.events
    p = run2(copy.deepcopy(t), "P6")
    for typ in ("RAIN_LEVEL", "WORLD_FLOOD", "CLOSURE_KNOWN"):
        assert [x[0] for x in evs(a, typ)] == [x[0] for x in evs(p, typ)]
    assert [d["rider"] for _, d in evs(a, "RIDER_STOP_EVENT")] == [d["rider"] for _, d in evs(p, "RIDER_STOP_EVENT")]


# ---------------------------------------------------------------- 4. no new trip in severe rain; never faster
def test_4_no_new_trip_in_severe_rain_and_active_legs_never_faster():
    e = run2(tape2("S10"))
    sev = []
    cur = None
    for t, d in evs(e, "RAIN_LEVEL"):
        if d["level"] == "SEVERE":
            cur = t
        elif cur is not None:
            sev.append((cur, t))
            cur = None
    assert sev, "the S10 tape must reach SEVERE"
    for t, d in evs(e, "OFFER_ROUTE"):
        assert not any(a <= t < b for a, b in sev), (t, d)
    started = {}
    for t, _, ty, d in e.events:
        if ty == "LEG_START":
            assert not any(a <= t < b for a, b in sev), ("leg started in severe rain", t, d["rider"])
            started[d["rider"]] = d["actual_s"]
        elif ty == "LEG_END" and d["rider"] in started:
            assert d["took_s"] + 1e-6 >= started.pop(d["rider"])  # a leg is never finished faster than it started
    res = audit(e.events, points=_points())
    assert "new_trip_in_severe_rain" not in res["by_check"] and "leg_started_in_severe_rain" not in res["by_check"]


# ---------------------------------------------------------------- 5 (sim). closures: held, never routed through
def test_5_known_closure_holds_new_routes():
    e = run2(tape2("S9"))
    res = audit(e.events, points=_points())
    assert "new_trip_through_known_closure" not in res["by_check"]
    assert "leg_started_through_known_closure" not in res["by_check"]
    kinds = [d.get("reason") or d.get("blocked") for _, d in evs(e, "CLOSURE_KNOWN") + evs(e, "CLOSURE_CHECKED")]
    assert kinds, "the S9 tape has a rider report and an operator check"
    opened = [d["section"] for _, d in evs(e, "CLOSURE_OPEN")]
    assert "C1" in opened  # the false report is cleared by the operator check


# ---------------------------------------------------------------- 6. reserves only when the scenario has them
def test_6_reserves_arrive_20_minutes_after_the_request_only_when_allowed():
    e = run2(tape2("S8"))
    req = evs(e, "RESERVE_REQUESTED")
    arr = evs(e, "RESERVE_ARRIVED")
    if req:
        assert arr and min(t for t, _ in arr) - min(t for t, _ in req) == pytest.approx(1200.0)
    none = run2(tape2("S7"))
    assert not evs(none, "RESERVE_ARRIVED")


# ---------------------------------------------------------------- 8. a collected bag is never duplicated without approval
def test_8_no_duplicate_without_operator_approval_and_consent():
    e = run2(tape2("S12"))
    for _, d in evs(e, "SHIPMENT_CREATED"):
        if d["kind"] == "duplicate":
            assert d["operator_approved"] and d["consent"] == "customer reply"
    bags = {d["order"] for _, d in evs(e, "BAG_WITH_STOPPED_RIDER")}
    dups = {d["parent"] for _, d in evs(e, "SHIPMENT_CREATED") if d["kind"] == "duplicate"}
    assert dups <= bags


# ---------------------------------------------------------------- 9. last-item competition
def test_9_two_orders_cannot_both_reserve_the_last_item():
    st = V2Stock({"S1": {"X": 1}})
    assert st.try_reserve("S1", "O1", {"X": 1}) == {}
    assert st.try_reserve("S1", "O2", {"X": 1}) == {"X": 1}
    assert st.line("S1", "X").reserved == 1


# ---------------------------------------------------------------- 10. recovery keeps old items until new ones are secured
def test_10_moves_reserve_the_new_store_before_releasing_the_old_one():
    e = run2(tape2("S13"))
    rows = [(i, ty, d) for i, (_, _, ty, d) in enumerate(e.events) if ty in ("STOCK_RESERVE", "STOCK_RELEASE", "RECOVERY_MOVE")]
    for i, ty, d in rows:
        if ty == "STOCK_RELEASE" and d.get("reason") == "moved_to_other_store":
            before = [r for r in rows if r[0] < i and r[1] == "STOCK_RESERVE" and r[2]["order"] == d["order"] and r[2].get("move")]
            assert before, f"order {d['order']} released before the new store was reserved"
    for _, d in evs(e, "STOCK_RELEASE"):
        assert d.get("reason")  # every release says why


def test_10_hidden_stock_errors_are_found_only_by_a_shelf_check():
    e = run2(tape2("S13"))
    for _, d in evs(e, "STOCK_RECOUNT"):
        assert d["found_by"]  # always found by a picking shelf check, never by the planner
    assert audit(e.events, points=_points())["valid"]


# ---------------------------------------------------------------- 11/12. consent recorded; split finishes with the last part
def test_11_every_substitution_and_split_has_consent():
    e = run2(tape2("S14"))
    modes = {d["order"]: d["mode"] for _, d in evs(e, "ORDER_ATTEMPT")}
    for _, d in evs(e, "SUBSTITUTED"):
        assert d["consent"] in ("pre-approved", "customer reply")
        if d["consent"] == "pre-approved":
            assert modes[d["order"].split(".")[0]] == "SUBSTITUTE"
    for _, d in evs(e, "SHIPMENT_CREATED"):
        assert d["consent"] == "customer reply"


def test_12_split_orders_finish_with_the_last_shipment():
    e = run2(tape2("S14"))
    recs = {r["id"]: r for r in _final_records(e)}
    for o in e.orders.values():
        kids = getattr(o, "split_children", [])
        if not kids or o.outcome != "DELIVERED":
            continue
        r = recs[o.id]
        if all(e.orders[k].outcome == "DELIVERED" for k in kids):
            assert r["v2_outcome"] == "SPLIT_COMPLETE"
            assert r["delivered_t"] == max([o.delivered_t] + [e.orders[k].delivered_t for k in kids])
        else:
            assert r["outcome"] == "PARTIAL"


# ---------------------------------------------------------------- 15. demo buttons cannot reach benchmark runs
def test_15_benchmark_engine_never_reads_judge_actions():
    import inspect
    from app.sim import engine_v2, runner_v2, tape_v2
    for mod in (engine_v2, runner_v2, tape_v2):
        src = inspect.getsource(mod)
        assert "JudgeAction" not in src and "judge_actions" not in src


# ---------------------------------------------------------------- 16. the auditor catches injected v2 violations
def _inject(events, typ, data, t, before):
    out = [list(x) for x in events]
    seq = max(x[1] for x in out) + 1
    out.insert(before, [t, seq, typ, data])
    return out


def test_16_auditor_catches_each_new_rule_violation():
    e = run2(tape2("S9"))
    base = [list(x) for x in e.events]
    pts = _points()
    assert audit(base, points=pts)["valid"], audit(base, points=pts)["by_check"]
    sev_i = next(i for i, x in enumerate(base) if x[2] == "RAIN_LEVEL")
    t0 = base[sev_i][0]
    route = next(d for _, d in evs(e, "OFFER_ROUTE"))
    known = next(i for i, x in enumerate(base) if x[2] == "CLOSURE_KNOWN")
    closed_t = base[known][0]
    c2 = base[next(i for i, x in enumerate(base) if x[2] == "RULESET")][3]["sections"]["C2"]
    near_a = min(pts, key=lambda p: abs(pts[p][0] - c2[0][0]) + abs(pts[p][1] - c2[0][1]))
    near_b = min(pts, key=lambda p: abs(pts[p][0] - c2[-1][0]) + abs(pts[p][1] - c2[-1][1]) + (p == near_a) * 9)
    cases = {
        "new_trip_in_severe_rain": _inject(_inject(base, "RAIN_LEVEL", {"level": "SEVERE", "frm": "HEAVY", "reasons": [],
                                                                         "stale": False, "version": 99}, t0, sev_i + 1),
                                           "OFFER_ROUTE", route, t0, sev_i + 2),
        "new_trip_through_known_closure": _inject(base, "OFFER_ROUTE", {**route, "legs": [[near_a, near_b, 2000.0]]},
                                                  closed_t, known + 1),
        "unapproved_substitution": _inject(base, "SUBSTITUTED", {"order": "O00001", "lines": {"X": "Y"}, "consent": None},
                                           closed_t, known + 1),
        "shipment_without_consent": _inject(base, "SHIPMENT_CREATED", {"order": "O00001.S9", "parent": "O00001",
                                                                       "kind": "split", "store": "S1", "lines": {},
                                                                       "consent": "timeout backup", "operator_approved": False},
                                            closed_t, known + 1),
        "transfer_received_without_dispatch": _inject(base, "TRANSFER_RECEIVE", {"id": "TR-X", "store": "S1",
                                                                                 "sku": "SKU-0001", "qty": 5},
                                                      closed_t, known + 1),
        "recount_below_reserved": _inject(base, "STOCK_RECOUNT", {"store": "S1", "sku": "SKU-0001", "written_off": 10 ** 6,
                                                                  "found_by": "x"}, closed_t, known + 1),
    }
    for check, events in cases.items():
        res = audit(events, points=pts)
        assert not res["valid"] and check in res["by_check"], (check, res["by_check"])


def test_16_v1_logs_are_judged_exactly_as_before():
    from tests.sim.simkit import run_engine, tape_for
    e = run_engine(tape_for("S3"))
    a, b = audit(e.events), audit(e.events, points=_points())
    assert a == b and "ruleset" not in a
