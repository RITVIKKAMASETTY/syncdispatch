"""Safety Guard (fake clock) and circuit breaker state changes."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import pytest

from app.adapters.clock import FakeClock
from app.adapters.routing.breaker import CLOSED, HALF_OPEN, OPEN, BreakerConfig, BreakerOpen, CallTimeout, CircuitBreaker
from app.adapters.routing.osrm import OsrmUnavailable
from app.adapters.routing.service import RoutingService
from app.domain import safety_guard as G
from app.domain.states import RiderStatus
from app.domain.work import WorkLedger
from app.ports import GeoPoint, RoadLeg

T0 = datetime(2026, 1, 5, 4, 30, tzinfo=timezone.utc)
LIM = G.SafetyLimits(max_planning_speed_kmh=30, max_continuous_work_s=4 * 3600, required_break_s=30 * 60,
                     max_shift_s=9 * 3600, caution_factor=1.25)
TRIP = G.TripPlan(distance_km=4, to_store_s=360, wait_at_store_s=0, to_customer_s=480, handover_s=60)  # 15 min


def ledger(status=RiderStatus.IDLE, work=0.0, shift=0.0, started=T0):
    return WorkLedger(status, date(2026, 1, 5), shift, work, started)


def test_fresh_rider_passes():
    d = G.check(LIM, ledger(), TRIP, T0, phase="offer")
    assert d.allowed and d.cautious_trip_s == pytest.approx(900 * 1.25)


def test_on_break_blocked():
    assert "on_break" in G.check(LIM, ledger(RiderStatus.ON_BREAK), TRIP, T0, phase="offer").reasons


def test_continuous_work_limit_uses_cautious_time():
    # 3h45m worked: 15 min trip x 1.25 = 18.75 min would cross 4h
    d = G.check(LIM, ledger(work=3 * 3600 + 45 * 60, shift=3 * 3600 + 45 * 60), TRIP, T0, phase="offer")
    assert not d.allowed and "would_exceed_continuous_work" in d.reasons
    # 3h40m worked: 3h58m45s after trip -> allowed
    assert G.check(LIM, ledger(work=3 * 3600 + 40 * 60, shift=3 * 3600 + 40 * 60), TRIP, T0, phase="offer").allowed


def test_open_segment_counts_with_fake_clock():
    clock = FakeClock(T0)
    led = ledger(work=0, shift=0, started=T0)
    assert G.check(LIM, led, TRIP, clock.now(), phase="offer").allowed
    clock.advance(hours=3, minutes=50)  # rider has been IDLE (working) since T0
    assert "would_exceed_continuous_work" in G.check(LIM, led, TRIP, clock.now(), phase="offer").reasons


def test_shift_limit():
    d = G.check(LIM, ledger(work=0, shift=8 * 3600 + 50 * 60), TRIP, T0, phase="offer")
    assert "would_exceed_shift" in d.reasons


def test_only_full_break_resets_work_and_off_duty_does_not():
    led = ledger(work=3 * 3600, shift=3 * 3600, started=T0)
    # 20 min break: no reset
    b = led.with_status(RiderStatus.ON_BREAK, T0, LIM.required_break_s)
    back = b.with_status(RiderStatus.IDLE, T0 + timedelta(minutes=20), LIM.required_break_s)
    assert back.work_seconds == 3 * 3600 and back.shift_seconds == 3 * 3600 + 20 * 60
    # off duty for 2 hours: no reset of work or shift
    off = led.with_status(RiderStatus.OFF_DUTY, T0, LIM.required_break_s)
    on = off.with_status(RiderStatus.IDLE, T0 + timedelta(hours=2), LIM.required_break_s)
    assert on.work_seconds == 3 * 3600 and on.shift_seconds == 3 * 3600
    # full 30 min break resets continuous work but shift keeps counting (breaks included)
    full = b.with_status(RiderStatus.IDLE, T0 + timedelta(minutes=30), LIM.required_break_s)
    assert full.work_seconds == 0 and full.shift_seconds == 3 * 3600 + 30 * 60


def test_speed_orders_and_fail_closed():
    fast = G.TripPlan(distance_km=20, to_store_s=600, wait_at_store_s=0, to_customer_s=600, handover_s=60)
    assert "plan_exceeds_max_speed" in G.check(LIM, ledger(), fast, T0, phase="offer").reasons
    two = G.TripPlan(4, 360, 0, 480, 60, orders=2)
    assert "too_many_orders_per_trip" in G.check(LIM, ledger(), two, T0, phase="offer").reasons
    assert G.check(LIM, None, TRIP, T0, phase="offer").reasons == ("missing_data",)
    assert not G.check(None, ledger(), TRIP, T0, phase="offer").allowed
    bad = G.TripPlan(float("nan"), 1, 0, 1, 1)
    assert not G.check(LIM, ledger(), bad, T0, phase="offer").allowed

    class Broken:
        status = RiderStatus.IDLE

        def current_work_seconds(self, now):
            raise RuntimeError("boom")
    d = G.check(LIM, Broken(), TRIP, T0, phase="offer")
    assert not d.allowed and d.reasons[0].startswith("guard_error")


def test_accept_phase_expects_busy():
    assert G.check(LIM, ledger(RiderStatus.BUSY), TRIP, T0, phase="accept").allowed
    assert not G.check(LIM, ledger(RiderStatus.IDLE), TRIP, T0, phase="accept").allowed


# ---------------------------------------------------------------- circuit breaker

def mk(clock=None, **kw):
    cfg = BreakerConfig(timeout_s=kw.pop("timeout_s", 0.3), **kw)
    return CircuitBreaker("t", clock or FakeClock(T0), cfg)


def fail():
    raise RuntimeError("down")


def call(b, fn):
    try:
        return b.call(fn)
    except (RuntimeError, BreakerOpen, CallTimeout) as e:
        return e


def test_breaker_needs_min_calls_before_opening():
    b = mk()
    for _ in range(9):
        call(b, fail)
    assert b.state == CLOSED  # 9 calls < 10 minimum
    call(b, fail)
    assert b.state == OPEN


def test_breaker_opens_at_50_percent_of_last_20():
    b = mk()
    for _ in range(11):
        call(b, lambda: 1)
    for _ in range(9):
        call(b, fail)
    assert b.state == CLOSED  # 9/20 = 45%
    call(b, fail)  # window now 10 ok + 10 fail = 50%
    assert b.state == OPEN


def test_breaker_open_half_open_closed_and_reopen():
    clock = FakeClock(T0)
    b = mk(clock)
    for _ in range(10):
        call(b, fail)
    assert b.state == OPEN
    assert isinstance(call(b, lambda: 1), BreakerOpen)  # rejects while open
    clock.advance(9.9)
    assert b.state == OPEN
    clock.advance(0.2)
    assert b.state == HALF_OPEN
    # any trial failure reopens
    call(b, fail)
    assert b.state == OPEN
    clock.advance(10)
    assert b.state == HALF_OPEN
    for _ in range(3):
        assert call(b, lambda: "ok") == "ok"
    assert b.state == CLOSED
    assert [t for t in b.transitions] == [(CLOSED, OPEN), (OPEN, HALF_OPEN), (HALF_OPEN, OPEN),
                                          (OPEN, HALF_OPEN), (HALF_OPEN, CLOSED)]


def test_half_open_allows_only_three_trials():
    clock = FakeClock(T0)
    b = mk(clock, timeout_s=2.0)
    for _ in range(10):
        call(b, fail)
    clock.advance(10)
    import threading
    gate = threading.Event()
    results = []

    def slow():
        gate.wait(1)
        return "ok"
    threads = [threading.Thread(target=lambda: results.append(call(b, slow))) for _ in range(3)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    assert isinstance(call(b, lambda: "x"), BreakerOpen)  # 4th concurrent trial rejected
    gate.set()
    for t in threads:
        t.join()
    assert b.state == CLOSED


def test_timeout_counts_as_failure():
    b = mk(timeout_s=0.05)
    for _ in range(10):
        r = call(b, lambda: time.sleep(0.2))
    assert isinstance(r, CallTimeout)
    assert b.state == OPEN


class FlakyProvider:
    """Stands in for OsrmRouting: raises OsrmUnavailable when 'down'."""
    name = "flaky"

    def __init__(self):
        self.fail = False

    def table(self, profile, origins, dests):
        if self.fail:
            raise OsrmUnavailable("down")
        return [[RoadLeg(180.0, 1000.0, "live", "dv-test") for _ in dests] for _ in origins]


def test_routing_service_falls_back_to_matching_cache_then_unavailable():
    clock = FakeClock(T0)
    p = FlakyProvider()
    svc = RoutingService(clock=clock, mode="live", live=p, matrix=None, data_versions={"dry": "dv-test", "rain": "dv-r"},
                         breaker_cfg=BreakerConfig(), process_name="t", session_factory=None)
    a, b, c = GeoPoint(1, 1, "A"), GeoPoint(2, 2, "B"), GeoPoint(3, 3, "C")
    assert svc.table("dry", [a], [b])[0][0].source == "live"
    p.fail = True
    got = svc.table("dry", [a], [b])[0][0]
    assert got.source == "cache" and got.duration_s == 180.0  # same points, profile, data and closure version
    assert svc.table("dry", [a], [c])[0][0] is None  # no matching data: unavailable, never zero
    assert svc.table("rain", [a], [b])[0][0] is None  # dry data is never used for rain
