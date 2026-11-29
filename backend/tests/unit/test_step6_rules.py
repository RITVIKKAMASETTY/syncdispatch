"""Step 6 shared rules (ruleset v2), pure: rain levels, capacity worked examples, intake, shortage levels, closures,
recovery consent / timeouts / replies, transfers (required tests 2, 3, 5, 6, 7, 11, 13 - rule level)."""
from __future__ import annotations

import pytest

from app.domain import capacity as cap
from app.domain import closures as CL
from app.domain import intake as IN
from app.domain import rain as RN
from app.domain import recovery as RC
from app.domain import shortage as SH
from app.domain import transfers as TR

R = RN.RainRules()


# ---------------------------------------------------------------- 2. rain boundaries and level changes
@pytest.mark.parametrize("mm,level", [(0, "DRY"), (0.01, "LIGHT"), (7.49, "LIGHT"), (7.5, "HEAVY"), (29.99, "HEAVY"),
                                      (30, "SEVERE"), (80, "SEVERE")])
def test_2_rain_boundaries(mm, level):
    assert RN.level_for_mm(R, mm) == level


def _feed(s, t0, t1, mm, step=60):
    for t in range(t0, t1 + 1, step):
        s = RN.on_reading(R, s, t, mm)
    return s


def test_2_stricter_at_once_even_several_levels():
    s = RN.on_reading(R, RN.RainState(), 0, 0.0)
    s = RN.on_reading(R, s, 60, 35.0)
    assert s.level == "SEVERE" and not s.new_trips_allowed and not s.batching_allowed


def test_2_relax_one_level_only_after_15_minutes_below_the_limit():
    s = RN.on_reading(R, RN.RainState(), 0, 35.0)
    s = _feed(s, 60, 60 + 840, 0.0)  # 14 minutes of dry readings
    assert s.level == "SEVERE"
    s = RN.on_reading(R, s, 60 + 900, 0.0)  # the 15th minute
    assert s.level == "HEAVY"  # one level, not straight to DRY
    s = _feed(s, 60 + 960, 60 + 900 + 840, 0.0)
    assert s.level == "HEAVY"
    s = RN.on_reading(R, s, 60 + 1800, 0.0)
    assert s.level == "LIGHT"
    s = _feed(s, 60 + 1860, 60 + 2700, 0.0)
    assert s.level == "DRY"


def test_2_a_reading_above_the_limit_restarts_the_relax_clock():
    s = RN.on_reading(R, RN.RainState(), 0, 12.0)
    s = _feed(s, 60, 600, 2.0)
    s = RN.on_reading(R, s, 660, 8.0)  # back above 7.5
    s = _feed(s, 720, 720 + 840, 2.0)
    assert s.level == "HEAVY"


def test_2_forecast_prepare_is_warning_only():
    s = RN.on_reading(R, RN.RainState(), 0, 0.0)
    p = RN.on_forecast(R, s, 0.6, 1800)
    assert p.prepare and p.level == "DRY"
    assert not RN.on_forecast(R, s, 0.59, 1800).prepare
    assert not RN.on_forecast(R, s, 0.9, 1801).prepare


def test_2_old_weather_data_never_relaxes_and_uses_at_least_heavy():
    s = RN.on_reading(R, RN.RainState(), 0, 3.0)
    assert s.level == "LIGHT"
    s = RN.on_tick(R, s, 301)  # newest reading is 5 min 1 s old
    assert s.stale and s.level == "HEAVY"
    sev = RN.on_tick(R, RN.on_reading(R, RN.RainState(), 0, 40.0), 400)
    assert sev.level == "SEVERE"  # a severe pause is kept
    back = RN.on_reading(R, s, 420, 0.0)  # data returns dry: no instant relax
    assert back.level == "HEAVY" and not back.stale


# ---------------------------------------------------------------- 3. capacity checks and the worked examples
def _riders_270_min():
    full = [cap.RiderWindow(f"R{i}", ((0.0, 1800.0),), 0.0, 1e9, "S1") for i in range(9)]
    on_break = cap.RiderWindow("R9", ((1800.0, 3600.0),), 0.0, 1e9, "S1")  # the 30 break minutes
    return full + [on_break]


def _decide(committed_min, trip_min):
    rules = cap.CapacityRules()
    half = trip_min * 60 / 2
    trip = cap.NewTrip("S1", 0.0, half, 0.0, half, "S1", 1.0)
    return cap.decide(rules, _riders_270_min(), committed_min * 60, trip, trip_min * 60, lambda a, b: 0.0)


def test_3_worked_example_18_minute_trips():
    assert cap.available_seconds(_riders_270_min(), 1800) == 270 * 60  # limit 0.85 x 270 = 229.5 min
    assert _decide(11 * 18, 18).outcome != cap.CapacityOutcome.REFUSED_CAPACITY  # 12 trips = 216 min fit
    assert _decide(12 * 18, 18).outcome == cap.CapacityOutcome.REFUSED_CAPACITY  # a 13th (234) is refused


def test_3_worked_example_12_minute_trips():
    assert _decide(18 * 12, 12).outcome != cap.CapacityOutcome.REFUSED_CAPACITY  # 19 trips = 228 min fit
    assert _decide(19 * 12, 12).outcome == cap.CapacityOutcome.REFUSED_CAPACITY


@pytest.mark.parametrize("load_min,outcome", [(189, "ACCEPT"), (190, "ACCEPT_WARNING"), (229.5, "ACCEPT_WARNING"),
                                              (230, "REFUSED_CAPACITY")])
def test_3_load_thresholds_70_and_85(load_min, outcome):
    rules = cap.CapacityRules()
    trip = cap.NewTrip("S1", 0.0, 0.0, 0.0, 0.0, "S1", 1.0)
    d = cap.decide(rules, _riders_270_min(), load_min * 60, trip, 0.0, lambda a, b: 0.0)
    assert d.outcome.value == outcome


def test_3_quote_over_30_minutes_is_refused():
    rules = cap.CapacityRules()
    trip = cap.NewTrip("S1", 1900.0, 60.0, 0.0, 60.0, "S1", 1.0)  # bag ready after 31+ minutes
    d = cap.decide(rules, _riders_270_min(), 0.0, trip, 120.0, lambda a, b: 0.0)
    assert d.outcome == cap.CapacityOutcome.REFUSED_CAPACITY and "quoted_eta_over_limit" in d.reasons


def _cap(outcome="ACCEPT", load=0.5):
    return cap.CapacityResult(cap.CapacityOutcome(outcome), load, 0.0, 0.0, 1.0, "R1", 900.0, ())


def test_3_intake_severe_and_later_slots():
    ir = IN.IntakeRules()
    assert IN.decide(ir, _cap(), "DRY", "NORMAL", False, [], 0.8).outcome == "ACCEPT"
    sev = IN.decide(ir, _cap(), "SEVERE", "NORMAL", False, [(1800.0, 0.5)], 0.8)
    assert sev.outcome == "LATER_SLOT" and sev.later_slot_start_s == 1800.0 and not sev.accepted
    assert IN.decide(ir, _cap(), "SEVERE", "NORMAL", False, [(1800.0, 0.9)], 0.8).outcome == "PAUSED"
    refused = IN.decide(ir, _cap("REFUSED_CAPACITY", 0.9), "DRY", "NORMAL", False, [(1800.0, 0.6)], 0.8)
    assert refused.outcome == "LATER_SLOT"


def test_6_intake_shortage_tightens_and_critical_pauses():
    ir = IN.IntakeRules()
    assert IN.decide(ir, _cap("ACCEPT_WARNING", 0.82), "DRY", "SHORTAGE", False, [], 0.8).outcome == "PAUSED"
    assert IN.decide(ir, _cap("ACCEPT_WARNING", 0.82), "DRY", "WATCH", False, [], 0.8).outcome == "ACCEPT_WARNING"
    assert IN.decide(ir, _cap(), "DRY", "NORMAL", True, [], 0.8).outcome == "PAUSED"  # this store is critical
    assert IN.decide(ir, _cap(), "LIGHT", "CRITICAL", False, [], 0.8).outcome == "PAUSED"


# ---------------------------------------------------------------- 6/7. shortage levels
SR = SH.ShortageRules()


def _x(ratio=1.0, load=0.3, packed=0.0, serve=True):
    return SH.ShortageInputs(ratio * 1000, 1000, load, packed, serve)


def test_6_shortage_levels_start_at_once():
    s = SH.ShortageState()
    assert SH.step(SR, s, 0, _x(0.89)).level == "WATCH"
    assert SH.step(SR, s, 0, _x(load=0.71)).level == "WATCH"
    assert SH.step(SR, s, 0, _x(0.74)).level == "SHORTAGE"
    assert SH.step(SR, s, 0, _x(packed=301)).level == "SHORTAGE"
    assert SH.step(SR, s, 0, _x(load=0.86)).level == "SHORTAGE"
    assert SH.step(SR, s, 0, _x(0.49)).level == "CRITICAL"
    assert SH.step(SR, s, 0, _x(serve=False)).level == "CRITICAL"


def test_6_shortage_relaxes_one_level_after_10_clear_minutes():
    s = SH.step(SR, SH.ShortageState(), 0, _x(0.4))
    assert s.level == "CRITICAL"
    for t in range(60, 600, 60):
        s = SH.step(SR, s, t, _x())
        assert s.level == "CRITICAL"
    s = SH.step(SR, s, 660, _x())
    assert s.level == "SHORTAGE"  # one level only
    s = SH.step(SR, s, 720, _x(0.4))
    assert s.level == "CRITICAL"  # stricter again at once


def test_7_shortage_rules_have_no_break_or_batch_settings():
    fields = set(SH.ShortageRules.__dataclass_fields__)
    assert not {f for f in fields if "break" in f or "batch" in f or "per_trip" in f}


def test_planned_rider_seconds_removes_planned_breaks():
    shifts = [("A", -3600.0, 7200.0), ("B", 600.0, 7200.0)]
    got = SH.planned_rider_seconds(shifts, 0.0, 1800.0, 1800.0, {"A": 900.0}.get)
    assert got == 900.0 + 1200.0


# ---------------------------------------------------------------- 5. closures
SEC = CL.Section("C9", "test", CL.densify([(12.9700, 77.6000), (12.9710, 77.6010)], 10))


def test_5_route_far_from_a_section_is_proved_to_avoid_it():
    a, b = (12.9500, 77.5800), (12.9520, 77.5820)
    assert CL.avoids(SEC, a, b, CL.haversine_m(a, b) * 1.4, 25)


def test_5_route_that_could_pass_the_section_is_not_proved():
    a, b = (12.9690, 77.5990), (12.9720, 77.6020)
    assert not CL.avoids(SEC, a, b, CL.haversine_m(a, b) * 1.2, 25)


def test_5_mismatched_or_missing_data_is_refused_matching_closure_matrix_is_used():
    st = CL.on_flood(CL.ClosureState(), "C9", 0.0)
    secs = {"C9": SEC}
    a, b = (12.9690, 77.5990), (12.9720, 77.6020)
    assert not CL.check_leg(st, secs, a, b, 600.0, 25).ok
    assert not CL.check_leg(st, secs, a, b, None, 25).ok  # no road data: held
    assert not CL.check_leg(st, secs, a, b, 600.0, 25, closure_matrix_version=0).ok  # open-road data never used
    assert CL.check_leg(st, secs, a, b, 600.0, 25, closure_matrix_version=st.closure_version).ok


def test_5_reopen_needs_world_clear_and_operator():
    st = CL.on_rider_report(CL.ClosureState(), "C9", 0.0)
    st = CL.on_operator_check(st, "C9", 10.0, blocked=True)
    assert "C9" in st.closed
    st2, ok = CL.on_operator_reopen(st, "C9", 20.0)
    assert not ok and "C9" in st2.closed  # operator alone cannot reopen
    st = CL.on_world_clear(st, "C9", 30.0)
    assert "C9" in st.closed  # clear alone does not reopen
    st, ok = CL.on_operator_reopen(st, "C9", 40.0)
    assert ok and "C9" not in st.closed and st.closure_version == 0


def test_5_unconfirmed_report_is_cleared_by_the_operator():
    st = CL.on_rider_report(CL.ClosureState(), "C9", 0.0)
    assert "C9" in st.closed  # blocked for new routes at once
    st = CL.on_operator_check(st, "C9", 10.0, blocked=False)
    assert "C9" not in st.closed


# ---------------------------------------------------------------- 11. recovery consent, timeouts, replies
def _sit(mode="SUBSTITUTE", backup="SEND_REST", sub_av=5, others=(), split=None):
    return RC.Situation(mode, backup, {"A": 2, "B": 1}, {"A": 1}, {"A": "A2", "B": "B2"} if mode == "SUBSTITUTE" else {},
                        {"A2": sub_av}, tuple(others), split, True)


def test_11_preapproved_substitute_is_used_with_recorded_consent():
    p = RC.plan(_sit())
    assert p.action == "SUBSTITUTE" and p.consent == "pre-approved" and p.detail["lines"] == {"A": "A2"}


def test_11_no_substitute_stock_moves_to_a_store_with_the_whole_order():
    p = RC.plan(_sit(sub_av=0, others=[RC.StoreOption("S2", True, 900.0)]))
    assert p.action == "MOVE" and p.detail["store_id"] == "S2"


def test_11_split_needs_consent_and_timeout_follows_the_saved_backup():
    split = RC.SplitOption("S3", {"A": 1}, True, 1200.0)
    s = _sit("SEND_REST", None, split=split)
    asked = RC.plan(s)
    assert asked.action == "ASK" and "SPLIT" in asked.detail["options"] and asked.detail["default"] == "SEND_REST"
    timed_out = RC.resolve(s, asked, None)
    assert timed_out.action == "SEND_REST" and timed_out.consent == "timeout backup"
    yes = RC.resolve(s, asked, "SPLIT")
    assert yes.action == "SPLIT" and yes.consent == "customer reply"


def test_11_ask_me_shows_only_valid_options():
    s = _sit("ASK_ME", "CANCEL")
    asked = RC.plan(s)
    assert asked.action == "ASK" and "MOVE" not in asked.detail["options"] and "SPLIT" not in asked.detail["options"]
    assert RC.resolve(s, asked, "MOVE").action == "CANCEL"  # an invalid reply counts as no reply


def test_11_late_and_duplicate_replies_are_harmless():
    box = RC.ReplyBox(deadline_t=120.0)
    assert box.timeout(121.0)
    assert not box.reply(125.0, "SEND_REST")  # after the timeout
    assert box.decided == "timeout" and box.choice is None
    box2 = RC.ReplyBox(deadline_t=120.0)
    assert box2.reply(30.0, "CANCEL")
    assert not box2.reply(31.0, "SEND_REST") and box2.choice == "CANCEL"
    assert not box2.timeout(121.0)


def test_11_send_rest_unsafe_asks_for_a_later_time_with_cancel_default():
    s = RC.Situation("SEND_REST", None, {"A": 2}, {"A": 1}, {}, {}, (), None, rest_passes=False)
    p = RC.plan(s)
    assert p.action == "LATER_TIME" and p.detail["default"] == "CANCEL"


# ---------------------------------------------------------------- 13. transfers
def test_13_worked_example():
    a = TR.SkuPosition("A", "X", 20, 0, 40, 20 / 3600, 5, None)
    b = TR.SkuPosition("B", "X", 80, 0, 40, 0.0, 10, None)
    assert TR.need(a) == 25 and TR.spare(b) == 30
    assert TR.quantity(TR.need(a), TR.spare(b), 120, 1) == 25
    assert abs(TR.shortage_in_s(a) - 3600) < 1e-6
    costs = TR.TransferCosts(300, 600, 0, 300, 150, 12, 60)
    props = TR.plan({("A", "X"): a, ("B", "X"): b}, lambda f, t: (1200.0, 4000.0), costs, 120, 1)  # 40 min door to door
    assert len(props) == 1 and props[0].qty == 25 and props[0].frm == "B" and props[0].to == "A"


def test_13_too_late_or_restock_in_time_means_no_transfer():
    a = TR.SkuPosition("A", "X", 20, 0, 40, 20 / 3600, 5, None)
    b = TR.SkuPosition("B", "X", 80, 0, 40, 0.0, 10, None)
    costs = TR.TransferCosts(300, 600, 0, 300, 150, 12, 60)
    assert TR.plan({("A", "X"): a, ("B", "X"): b}, lambda f, t: (3000.0, 4000.0), costs, 120, 1) == []
    a2 = TR.SkuPosition("A", "X", 20, 0, 40, 20 / 3600, 5, 1800.0)  # restock in 30 min, shortage in 60
    assert TR.plan({("A", "X"): a2, ("B", "X"): b}, lambda f, t: (600.0, 4000.0), costs, 120, 1) == []


def test_13_transfer_states():
    assert TR.can_move("SUGGESTED", "APPROVED") and TR.can_move("RESERVED", "CANCELLED")
    assert not TR.can_move("IN_TRANSIT", "CANCELLED")  # after dispatch: tracked until received or returned
    assert not TR.can_move("RECEIVED", "IN_TRANSIT")
