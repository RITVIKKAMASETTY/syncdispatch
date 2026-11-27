"""Step 2 required tests 4-11 (road routing, conditions, fallback, store choice, eligibility)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.adapters.db.models import Alert, Assignment, Inventory, Order, Rider
from app.adapters.routing.breaker import CLOSED, HALF_OPEN, OPEN, BreakerConfig
from app.adapters.routing.matrix import IDENTITY_KEYS, MatrixMismatch, ProfileMatrix, expected_identity
from app.adapters.routing.osrm import OsrmBadRequest, OsrmRouting
from app.adapters.routing.points import PointRegistry
from app.adapters.routing.service import RoutingService
from app.domain.travel import Condition, default_rules
from app.ports import NO_ROUTE, GeoPoint, RoadLeg
from app.services import checkout, dispatch, rider_ops, travel_effects
from app.services.common import plan_trip
from app.services.travel import current_condition, leg_m, leg_s, set_condition
from tests.conftest import common_sku, set_stock, stock
from tests.helpers import Pipeline, on_duty, place

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
MAP_DIR, DATA_DIR = ROOT / "map", ROOT / "data"
IST = timezone(timedelta(hours=5, minutes=30))


def ist(h, m=0, s=0):
    return datetime(2026, 1, 5, h, m, s, tzinfo=IST).astimezone(timezone.utc)


def stocked(sf, qty=50):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, qty)
    return sku


# ---------------------------------------------------------------- 4. matrix mode is repeatable, no network

BENCH_SCRIPT = textwrap.dedent('''
    import hashlib, json, socket, sys
    from datetime import datetime, timezone
    def _blocked(*a, **k):
        raise RuntimeError("NETWORK ACCESS ATTEMPTED")
    class _NoNetSocket(socket.socket):
        def connect(self, *a, **k): _blocked()
        def connect_ex(self, *a, **k): _blocked()
    socket.socket = _NoNetSocket; socket.create_connection = _blocked; socket.getaddrinfo = _blocked
    from pathlib import Path
    from app.adapters.clock import FakeClock
    from app.adapters.routing.breaker import BreakerConfig
    from app.adapters.routing.matrix import MatrixRouting
    from app.adapters.routing.points import PointRegistry
    from app.adapters.routing.service import RoutingService
    from app.domain.travel import default_rules
    from app.services.travel import ConditionState, TravelPlanner
    root = Path(sys.argv[1])
    reg = PointRegistry.load(root / "map", root / "data")
    m = MatrixRouting(root / "data", root / "map", reg)
    svc = RoutingService(clock=FakeClock(), mode="benchmark", live=None, matrix=m, data_versions=m.versions(),
                         breaker_cfg=BreakerConfig(), process_name="bench")
    pl = TravelPlanner(svc, default_rules())
    ids = reg.ids
    pts = [reg.get(i) for i in ids[::37]]
    out = []
    for cond in ("DRY", "LIGHT", "HEAVY"):
        st = ConditionState(cond, 1, 0)
        cells = svc.table(pl.profile(st), pts, pts)
        for t in (datetime(2026, 1, 5, 2, 0, tzinfo=timezone.utc), datetime(2026, 1, 5, 4, 0, tzinfo=timezone.utc)):
            out.append([[None if not hasattr(c, "duration_s") else round(pl.planned(c.duration_s, st, t), 6)
                         for c in row] for row in cells])
    print(hashlib.sha256(json.dumps(out).encode()).hexdigest(), len(pts))
''')


def test_4_matrix_mode_identical_across_fresh_processes_without_network(tmp_path):
    script = tmp_path / "bench.py"
    script.write_text(BENCH_SCRIPT)
    hashes = []
    for seed in ("1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(BACKEND)}
        r = subprocess.run([sys.executable, str(script), str(ROOT)], cwd=BACKEND, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
        hashes.append(r.stdout.split()[0])
    assert hashes[0] == hashes[1]


# ---------------------------------------------------------------- 5. mismatched matrices are rejected

def _copy_matrix(tmp_path, profile="dry") -> Path:
    dst = tmp_path / profile
    shutil.copytree(DATA_DIR / "matrix" / profile, dst)
    return dst


@pytest.mark.parametrize("field,value", [
    ("map_sha256", "0" * 64), ("profile_hash", "1" * 64), ("osrm_version", "v0.0.0"), ("osrm_digest", "sha256:bad"),
    ("data_version", "other"), ("points_sha256", "2" * 64), ("closure_version", 1), ("profile", "rain"),
])
def test_5_changed_identity_is_rejected(tmp_path, field, value):
    reg = PointRegistry.load(MAP_DIR, DATA_DIR)
    want = expected_identity("dry", MAP_DIR, reg, 0)
    folder = _copy_matrix(tmp_path)
    ProfileMatrix(folder, want)  # unchanged copy loads
    man = json.loads((folder / "manifest.json").read_text())
    man["identity"][field] = value
    (folder / "manifest.json").write_text(json.dumps(man))
    with pytest.raises(MatrixMismatch) as e:
        ProfileMatrix(folder, want)
    assert field in str(e.value)


def test_5_changed_points_or_corrupt_file_are_rejected(tmp_path):
    reg = PointRegistry.load(MAP_DIR, DATA_DIR)
    pts = json.loads((DATA_DIR / "map" / "points" / "points.json").read_text())["points"]
    fewer = PointRegistry(pts[:-1])  # one point removed
    with pytest.raises(MatrixMismatch):
        ProfileMatrix(DATA_DIR / "matrix" / "dry", expected_identity("dry", MAP_DIR, fewer, 0))
    with pytest.raises(MatrixMismatch):  # never dry data for rain
        ProfileMatrix(DATA_DIR / "matrix" / "dry", expected_identity("rain", MAP_DIR, reg, 0))
    folder = _copy_matrix(tmp_path)
    f = folder / "durations_s.f32.zlib"
    b = bytearray(f.read_bytes())
    b[100] ^= 0xFF
    f.write_bytes(bytes(b))
    with pytest.raises(MatrixMismatch):
        ProfileMatrix(folder, expected_identity("dry", MAP_DIR, reg, 0))
    assert set(IDENTITY_KEYS) >= {"map_sha256", "profile_hash", "osrm_version", "points_sha256", "closure_version"}


# ---------------------------------------------------------------- 6. conditions and factors, exactly once

def test_6_time_of_day_boundaries_and_condition_rules():
    r = default_rules()
    assert r.tod_factor(ist(7, 59, 59)) == 1.0
    assert r.tod_factor(ist(8, 0)) == 1.3  # start included
    assert r.tod_factor(ist(10, 59, 59)) == 1.3
    assert r.tod_factor(ist(11, 0)) == 1.0  # end excluded
    assert r.tod_factor(ist(16, 59, 59)) == 1.0
    assert r.tod_factor(ist(17, 0)) == 1.4
    assert r.tod_factor(ist(21, 0)) == 1.0
    assert r.rule("DRY").base_profile == "dry" and r.rule("LIGHT").base_profile == "dry"
    assert r.rule("HEAVY").base_profile == "rain"
    assert r.adjust(100, "DRY", ist(12)) == pytest.approx(100)
    assert r.adjust(100, "LIGHT", ist(9)) == pytest.approx(100 * 1.3 * 1.2)
    assert r.adjust(100, "HEAVY", ist(18)) == pytest.approx(100 * 1.4 * 1.2)
    assert r.handover_s("DRY") == 60 and r.handover_s("LIGHT") == 60 and r.handover_s("HEAVY") == 120
    assert r.rule("HEAVY").planning_speed_cap_kmh == 20 and r.rule("LIGHT").planning_speed_cap_kmh == 30
    with pytest.raises(ValueError):
        default_rules(windows="08:00-11:00=0.9")


def test_6_orders_store_base_values_and_eta_applies_factors_once(sf, ctx, clock):
    sku = stocked(sf)
    clock.set(ist(12, 0))  # factor 1.0 window
    oid, store = place(sf, ctx, customer="C04", items={sku: 1})
    raw = ctx.routing.table("dry", [ctx.points.get(store)], [ctx.points.get("C04")])[0][0]
    raw_rain = ctx.routing.table("rain", [ctx.points.get(store)], [ctx.points.get("C04")])[0][0]
    with sf() as s:
        o = s.get(Order, oid)
        assert o.base_to_customer_dry_s == pytest.approx(raw.duration_s)  # stored UNADJUSTED
        assert o.base_to_customer_rain_s == pytest.approx(raw_rain.duration_s)
        assert o.eta_info["factor"] == 1.0 and o.eta_info["condition"] == "DRY"
        first = o.first_eta_at
    with sf() as s, s.begin():
        set_condition(s, ctx, "HEAVY", "test")
    clock.set(ist(18, 0))  # factor 1.4
    for _ in range(3):  # repeated refreshes must not compound factors
        with sf() as s, s.begin():
            travel_effects.apply_condition_change(s, ctx, type("E", (), {"version": current_condition(s).version})())
    with sf() as s:
        o = s.get(Order, oid)
        assert o.eta_info["profile"] == "rain" and o.eta_info["factor"] == pytest.approx(1.4 * 1.2)
        assert o.eta_info["planned_travel_s"] == pytest.approx(raw_rain.duration_s * 1.4 * 1.2)
        assert o.eta_info["handover_s"] == 120
        assert o.first_eta_at == first  # never overwritten


# ---------------------------------------------------------------- 7. stopping each OSRM instance

def compose(*args):
    return subprocess.run(["docker", "compose", "--project-directory", str(ROOT), "-f", str(ROOT / "docker-compose.yml"),
                           "--profile", "osrm-test", *args], capture_output=True, text=True, timeout=180)


@pytest.mark.resilience
@pytest.mark.parametrize("down", ["dry", "rain"])
def test_7_stopping_an_osrm_instance_opens_its_breaker_and_uses_matching_matrix(ctx, clock, down):
    other = "rain" if down == "dry" else "dry"
    svc = ctx.routing
    a, b = ctx.points.get("S1"), ctx.points.get("D0001")
    expected = svc.matrix.table(down, [a], [b])[0][0]
    assert svc.table(down, [a], [b])[0][0].source == "live"
    r = compose("stop", f"osrm-{down}-test")
    assert r.returncode == 0, r.stderr
    try:
        for _ in range(10):
            got = svc.table(down, [a], [b])[0][0]
            assert got.source == "matrix" and got.duration_s == pytest.approx(expected.duration_s)
        assert svc.breakers[down].state == OPEN
        assert svc.table(other, [a], [b])[0][0].source == "live"  # separate breaker per instance
        assert svc.breakers[other].state == CLOSED
    finally:
        r = compose("up", "-d", "--wait", f"osrm-{down}-test")
        assert r.returncode == 0, r.stderr
    clock.advance(seconds=ctx.settings.breaker_open_seconds)
    assert svc.breakers[down].state == HALF_OPEN
    for _ in range(ctx.settings.breaker_half_open_trials):
        assert svc.table(down, [a], [b])[0][0].source == "live"
    assert svc.breakers[down].state == CLOSED


# ---------------------------------------------------------------- 8. neither live nor matching saved data

def test_8_no_live_no_matching_data_means_no_assignment(sf, ctx, clock, mem_bus):
    sku = stocked(sf)
    on_duty(sf, ctx, "R03")
    oid, _ = place(sf, ctx, customer="C07", items={sku: 1})
    ctx.faults.set_routing_mode("fail")
    saved = ctx.routing.matrix
    ctx.routing.matrix = None
    try:
        with sf() as s, s.begin():  # move the rider to a point never routed before: nothing cached
            s.get(Rider, "R03").point_id = "D1999"
        Pipeline(ctx, mem_bus).drain()
        with sf() as s:
            assert s.get(Order, oid).dispatch_wait_reason == "ROUTING_UNAVAILABLE"
            assert s.execute(select(func.count()).select_from(Assignment)).scalar() == 0
            assert s.execute(select(func.count()).select_from(Alert).where(Alert.kind == "assignment_held_routing")).scalar() == 1
    finally:
        ctx.routing.matrix = saved
        ctx.faults.set_routing_mode("none")


# ---------------------------------------------------------------- 9. valid no-route does not open the breaker

@pytest.mark.osrm
def test_9_no_route_and_bad_request_do_not_open_breaker(ctx, clock, tmp_path_factory):
    from tests.routing.osrm_fixture import FixtureServer, OsmBuilder, pt
    b = OsmBuilder()
    for block in (0, 1):  # two separate networks: no route between them
        n = [b.node(*pt(0, i, block)) for i in range(3)]
        b.way(n, highway="residential")
    srv = FixtureServer(tmp_path_factory.mktemp("noroute"), "dry")
    srv.build(b.xml())
    srv.start()
    try:
        live = OsrmRouting({"dry": f"http://127.0.0.1:{srv.port}", "rain": f"http://127.0.0.1:{srv.port}"},
                           {"dry": None, "rain": None})
        svc = RoutingService(clock=clock, mode="live", live=live, matrix=None, data_versions={"dry": "x", "rain": "x"},
                             breaker_cfg=BreakerConfig(timeout_s=2.0), process_name="t9")
        a = GeoPoint(*pt(0, 0.5, 0))
        z = GeoPoint(*pt(0, 1.5, 1))
        for _ in range(15):
            assert svc.table("dry", [a], [z])[0][0] is NO_ROUTE
            assert svc.shape("dry", a, z) is None  # "Route line unavailable", never a straight line
        with pytest.raises(OsrmBadRequest):
            live.table("dry", [GeoPoint(200.0, 500.0)], [z])  # invalid coordinate: a bad request, not an outage
        for _ in range(12):
            svc.table("dry", [GeoPoint(200.0, 500.0)], [z])
        snap = svc.breakers["dry"].snapshot()
        assert snap["state"] == CLOSED and snap["failures_in_window"] == 0
    finally:
        srv.stop()


# ---------------------------------------------------------------- 10. road-time store choice, no overselling

def test_10_store_choice_uses_lowest_road_time_with_tie_breaks(sf, ctx, clock):
    sku = stocked(sf)
    for cust in ("C01", "C05", "C09", "C13", "C17"):
        prep = checkout.prepare(ctx, cust)
        keys = [(r.planned_s, r.distance_m, r.store_id) for r in prep.ranked]
        assert keys == sorted(keys)
        oid, store = place(sf, ctx, customer=cust, items={sku: 1})
        assert store == prep.ranked[0].store_id
        with sf() as s:
            assert s.get(Order, oid).routing_info["store_choice"]["ranked"][0] == store


def test_10_stock_changing_during_routing_cannot_oversell(sf, ctx, monkeypatch):
    sku = stocked(sf, qty=1)
    first = checkout.prepare(ctx, "C02").ranked[0].store_id
    real = checkout.prepare

    def racing_prepare(c, loc):
        prep = real(c, loc)
        set_stock(sf, first, sku, 1, reserved=1)  # someone else reserves the last unit during our routing
        return prep
    monkeypatch.setattr(checkout, "prepare", racing_prepare)
    oid, store = place(sf, ctx, customer="C02", items={sku: 1})
    assert store != first
    assert stock(sf, first, sku) == (1, 1) and stock(sf, store, sku) == (1, 1)
    with sf() as s:
        bad = s.execute(select(func.count()).select_from(Inventory).where(Inventory.reserved > Inventory.on_hand)).scalar()
    assert bad == 0


# ---------------------------------------------------------------- 11. eligibility uses the full road trip, fails closed

def _calibrate(sf, ctx, rider, order_id):
    prep = dispatch.prepare(ctx, order_id)
    legs = prep.to_store[rider]
    with sf() as s:
        o = s.get(Order, order_id)
        st = current_condition(s)
        trip = plan_trip(ctx, o, leg_s(legs.dry), leg_m(legs.dry), st, ctx.clock.now())
    return trip


@pytest.mark.parametrize("margin_s,allowed", [(-30, True), (+30, False)])
def test_11_eligibility_counts_store_to_customer_and_handover(sf, ctx, mem_bus, margin_s, allowed):
    sku = stocked(sf)
    on_duty(sf, ctx, "R05")
    oid, _ = place(sf, ctx, customer="C10", items={sku: 1})
    trip = _calibrate(sf, ctx, "R05", oid)
    cautious = trip.estimate_s * ctx.limits.caution_factor
    rider_leg_only = trip.to_store_s * ctx.limits.caution_factor
    assert cautious - rider_leg_only > 120  # the customer leg + handover matter
    with sf() as s, s.begin():
        r = s.get(Rider, "R05")
        # boundary of the shared rule: cautious trip must end before (limit - planning reserve, Step 3)
        r.work_seconds = ctx.limits.max_continuous_work_s - ctx.limits.planning_reserve_s - cautious + margin_s
        r.shift_seconds = r.work_seconds
        r.segment_started_at = ctx.clock.now()
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        n = s.execute(select(func.count()).select_from(Assignment).where(Assignment.order_id == oid)).scalar()
        assert (n == 1) == allowed
        if not allowed:
            assert s.get(Order, oid).dispatch_wait_reason == "ALL_RIDERS_BLOCKED_BY_SAFETY"


def test_11_missing_road_data_fails_closed_on_accept(sf, ctx, mem_bus):
    sku = stocked(sf)
    on_duty(sf, ctx, "R06")
    oid, _ = place(sf, ctx, customer="C14", items={sku: 1})
    Pipeline(ctx, mem_bus).drain()
    with sf() as s, s.begin():
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
        a.base_to_store_dry_s = None  # required data missing
        aid = a.id
    with sf() as s, s.begin():
        res = rider_ops.accept(s, ctx, "R06", aid)
    assert not res.accepted and "missing_data" in res.reasons


def test_delivery_moves_rider_saved_point_to_delivery_point(sf, ctx, mem_bus):
    from app.services import store_ops
    sku = stocked(sf)
    on_duty(sf, ctx, "R07")
    oid, store = place(sf, ctx, customer="C15", items={sku: 1})
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        aid = s.execute(select(Assignment.id).where(Assignment.order_id == oid)).scalar()
    for fn in (lambda s: rider_ops.accept(s, ctx, "R07", aid), lambda s: store_ops.start_picking(s, ctx, store, oid)):
        with sf() as s, s.begin():
            fn(s)
    with sf() as s:
        items = [i.id for i in s.get(Order, oid).items]
    for i in items:
        with sf() as s, s.begin():
            store_ops.set_item_picked(s, ctx, store, oid, i, True)
    for fn in (lambda s: store_ops.mark_packed(s, ctx, store, oid), lambda s: rider_ops.arrive(s, ctx, "R07", aid),
               lambda s: rider_ops.collect(s, ctx, "R07", aid), lambda s: rider_ops.deliver(s, ctx, "R07", aid)):
        with sf() as s, s.begin():
            fn(s)
    with sf() as s:
        r = s.get(Rider, "R07")
        assert r.point_id == "C15" and (r.lat, r.lng) == (ctx.points.get("C15").lat, ctx.points.get("C15").lng)


def test_condition_change_alerts_ops_for_active_trip_that_would_cross_a_limit(sf, ctx, mem_bus):
    sku = stocked(sf)
    on_duty(sf, ctx, "R08")
    oid, _ = place(sf, ctx, customer="C16", items={sku: 1})
    Pipeline(ctx, mem_bus).drain()
    with sf() as s:
        aid = s.execute(select(Assignment.id).where(Assignment.order_id == oid)).scalar()
    with sf() as s, s.begin():
        assert rider_ops.accept(s, ctx, "R08", aid).accepted
    with sf() as s, s.begin():
        a = s.get(Assignment, aid)
        r = s.get(Rider, "R08")
        r.work_seconds = ctx.limits.max_continuous_work_s - a.plan_cautious_s - 10  # fits in DRY only
        r.segment_started_at = ctx.clock.now()
        set_condition(s, ctx, "HEAVY", "test")
    Pipeline(ctx, mem_bus).drain()  # dispatch-worker consumes world.events
    with sf() as s:
        al = s.execute(select(Alert).where(Alert.kind == "active_trip_condition_risk")).scalars().all()
        assert len(al) == 1 and "speed up" in al[0].message and al[0].rider_id == "R08"
        assert s.get(Assignment, aid).status == "ACCEPTED"  # informs ops; never changes the rider's task
