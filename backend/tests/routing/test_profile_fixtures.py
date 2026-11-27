"""Required tests 2 and 3 (part): the two-wheeler profiles on small controlled map fixtures.

Every scenario is a separate little network ("block"). The shapes:

  one-way style blocks:      q0 ─────────── q1          detour (two-way residential), 4 units
                             │               │
                             p0 ═══ D ═════ p1          direct way D under test, 2 units
                                s →→→→→→→ t

  restriction blocks:        d1 ── d2
                             │      \\
                             │       n
                             │       │ (WN)
                             w ═WX═ c                  s sits on WX; route s → n
"""
from __future__ import annotations

import pytest

from tests.routing.osrm_fixture import U, FixtureServer, OsmBuilder, pt

pytestmark = pytest.mark.osrm

M = 221.0  # metres per grid unit (approx.)

DIRECT_CASES = {
    # name: (tags on D, expected east (s->t) uses direct, expected west (t->s) uses direct)
    "oneway": ({"highway": "residential", "oneway": "yes"}, True, False),
    "oneway_reverse": ({"highway": "residential", "oneway": "-1"}, False, True),
    "oneway_motorcycle_no": ({"highway": "residential", "oneway": "yes", "oneway__motorcycle": "no"}, True, True),
    "oneway_motorcycle_yes": ({"highway": "residential", "oneway__motorcycle": "yes"}, True, False),
    "roundabout_implied": ({"highway": "residential", "junction": "roundabout"}, True, False),
    "motorcycle_no": ({"highway": "residential", "motorcycle": "no"}, False, False),
    "motor_vehicle_no": ({"highway": "residential", "motor_vehicle": "no"}, False, False),
    "access_no_motorcycle_yes": ({"highway": "residential", "access": "no", "motorcycle": "yes"}, True, True),
    "motorcar_no_only": ({"highway": "residential", "motorcar": "no"}, True, True),
    "vehicle_no": ({"highway": "residential", "vehicle": "no"}, False, False),
    "psv_only": ({"highway": "residential", "access": "psv"}, False, False),
}

EXCLUDED_CASES = {
    "footway_with_motor_vehicle_yes": {"highway": "footway", "motor_vehicle": "yes"},
    "pedestrian": {"highway": "pedestrian"},
    "cycleway_with_motorcycle_yes": {"highway": "cycleway", "motorcycle": "yes"},
    "path": {"highway": "path"},
    "steps": {"highway": "steps"},
    "motorway": {"highway": "motorway"},
    "motorway_link": {"highway": "motorway_link"},
    "ferry_route": {"route": "ferry"},
}

RESTRICTION_CASES = {
    # name: (relation tags, direct turn allowed for two-wheelers?)
    "no_left_turn": ({"restriction": "no_left_turn"}, False),
    "no_left_turn_except_motorcycle": ({"restriction": "no_left_turn", "except": "motorcycle"}, True),
    "restriction_motorcycle": ({"restriction__motorcycle": "no_left_turn"}, False),
    "restriction_motorcar_only": ({"restriction__motorcar": "no_left_turn"}, True),
}

# speed cases: tags -> (expected dry km/h, expected rain km/h)
SPEED_CASES = {
    "primary_default": ({"highway": "primary"}, 30, 20),
    "trunk_default": ({"highway": "trunk"}, 30, 20),
    "residential_default": ({"highway": "residential"}, 25, 20),
    "service_default": ({"highway": "service"}, 15, 15),
    "living_street_default": ({"highway": "living_street"}, 10, 10),
    "maxspeed_15_lower_stays_lower": ({"highway": "tertiary", "maxspeed": "15"}, 12, 12),
    "maxspeed_20": ({"highway": "unclassified", "maxspeed": "20"}, 16, 16),
    "maxspeed_80_capped": ({"highway": "trunk", "maxspeed": "80"}, 30, 20),
    "maxspeed_none_capped": ({"highway": "primary", "maxspeed": "none"}, 30, 20),
    "maxspeed_in_urban": ({"highway": "secondary", "maxspeed": "IN:urban"}, 30, 20),
    "maxspeed_mph": ({"highway": "secondary", "maxspeed": "25 mph"}, 30, 20),
    "maxspeed_forward_backward": ({"highway": "primary", "maxspeed__forward": "15", "maxspeed__backward": "60"}, 12, 12),
    "surface_gravel": ({"highway": "primary", "surface": "gravel"}, 30, 20),
    "surface_mud": ({"highway": "primary", "surface": "mud"}, 10, 10),
}


def build_fixture() -> tuple[OsmBuilder, dict]:
    b = OsmBuilder()
    meta: dict = {"direct": {}, "excluded": {}, "restriction": {}, "speed": {}}
    block = 0
    for name, (tags, _, _) in list(DIRECT_CASES.items()) + [(k, (v, None, None)) for k, v in EXCLUDED_CASES.items()]:
        p0, p1 = b.node(*pt(0, 0, block)), b.node(*pt(0, 2, block))
        q0, q1 = b.node(*pt(1, 0, block)), b.node(*pt(1, 2, block))
        mid = b.node(*pt(0, 1, block))
        b.way([p0, mid, p1], **tags)
        b.way([p0, q0, q1, p1], highway="residential")
        key = "excluded" if name in EXCLUDED_CASES else "direct"
        meta[key][name] = {"s": pt(0, 0.2, block), "t": pt(0, 1.8, block), "mid": pt(0, 1, block)}
        block += 1
    for name, (rtags, _) in RESTRICTION_CASES.items():
        w, c, n = b.node(*pt(0, 0, block)), b.node(*pt(0, 1, block)), b.node(*pt(1, 1, block))
        d1, d2 = b.node(*pt(2, 0, block)), b.node(*pt(2, 1, block))
        wx = b.way([w, c], highway="residential")
        wn = b.way([c, n], highway="residential")
        b.way([w, d1, d2, n], highway="residential")
        b.restriction(wx, c, wn, **rtags)
        meta["restriction"][name] = {"s": pt(0, 0.7, block), "n": pt(1, 1, block)}
        block += 1
    for name, (tags, _, _) in SPEED_CASES.items():
        refs = [b.node(*pt(0, i * 0.5, block)) for i in range(11)]  # 5 units long, ~1.1 km
        b.way(refs, **tags)
        meta["speed"][name] = {"a": pt(0, 0.5, block), "b": pt(0, 4.5, block)}
        block += 1
    return b, meta


@pytest.fixture(scope="module", params=["dry", "rain"])
def server(request, tmp_path_factory):
    b, meta = build_fixture()
    s = FixtureServer(tmp_path_factory.mktemp(f"osrm-{request.param}"), request.param)
    s.build(b.xml())
    s.start()
    yield s, meta
    s.stop()


def route_m(srv: FixtureServer, a, b) -> float | None:
    j = srv.route(a, b)
    return j["routes"][0]["distance"] if j["code"] == "Ok" else None


@pytest.mark.parametrize("name", list(DIRECT_CASES))
def test_oneway_and_access(server, name):
    srv, meta = server
    _, east_direct, west_direct = DIRECT_CASES[name]
    m = meta["direct"][name]
    east = route_m(srv, m["s"], m["t"])
    west = route_m(srv, m["t"], m["s"])
    # direct along D is 1.6 units; the detour is at least 4.4 units
    for got, want_direct, label in ((east, east_direct, "east"), (west, west_direct, "west")):
        assert got is not None, f"{name} {label}: no route"
        if want_direct:
            assert got < 2.0 * M, f"{name} {label}: expected direct ({got:.0f} m)"
        else:
            assert got > 3.5 * M, f"{name} {label}: expected detour ({got:.0f} m)"


@pytest.mark.parametrize("name", list(EXCLUDED_CASES))
def test_excluded_roads_are_not_in_the_graph(server, name):
    srv, meta = server
    m = meta["excluded"][name]
    # the middle of D is 1 unit from any routable road; it must not snap onto D itself
    assert srv.nearest_m(m["mid"]) > 0.8 * M, f"{name} is routable but must be excluded"
    got = route_m(srv, m["s"], m["t"])
    assert got is None or got > 3.0 * M


@pytest.mark.parametrize("name", list(RESTRICTION_CASES))
def test_turn_restrictions(server, name):
    srv, meta = server
    _, allowed = RESTRICTION_CASES[name]
    m = meta["restriction"][name]
    got = route_m(srv, m["s"], m["n"])
    assert got is not None
    if allowed:
        assert got < 1.6 * M, f"{name}: expected the direct left turn ({got:.0f} m)"
    else:
        assert got > 3.5 * M, f"{name}: restricted turn was used ({got:.0f} m)"


@pytest.mark.parametrize("name", list(SPEED_CASES))
def test_speed_defaults_maxspeed_and_cap(server, name):
    srv, meta = server
    _, dry, rain = SPEED_CASES[name]
    want = dry if srv.profile == "dry" else rain
    m = meta["speed"][name]
    j = srv.route(m["a"], m["b"])
    assert j["code"] == "Ok"
    r = j["routes"][0]
    kmh = r["distance"] / r["duration"] * 3.6  # m/s -> km/h
    # 0.1 s duration storage on a ~880 m straight route moves the speed by < 0.05 km/h
    assert kmh == pytest.approx(want, abs=0.3), f"{name} [{srv.profile}]: {kmh:.2f} km/h, expected {want}"
    cap = 30 if srv.profile == "dry" else 20
    assert kmh <= cap + 0.05
