import copy
import json

import pytest

from hs.engine import HYPERSPEED, MAX_BATCH, TRADITIONAL, simulate
from hs.picking import pick_plan
from hs.runner import run
from hs.scenario import ScenarioConfig, build_scenario
from hs.world import MAX_SPEED_KMH

JUDGE = {"items": [{"sku": "DY01", "qty": 2}, {"sku": "BK01", "qty": 1}], "lat": 12.9705, "lng": 77.6075}


@pytest.fixture(scope="module")
def result():
    return run(ScenarioConfig(seed=11, customer_order=JUDGE))


def test_same_seed_same_results():
    a = run(ScenarioConfig(seed=5, order_count=60))
    b = run(ScenarioConfig(seed=5, order_count=60))
    for p in (TRADITIONAL, HYPERSPEED):
        assert json.dumps(a["policies"][p]["orders"], sort_keys=True) == json.dumps(b["policies"][p]["orders"], sort_keys=True)


def test_policies_do_not_share_or_mutate_state():
    scen = build_scenario(ScenarioConfig(seed=3, order_count=80))
    before = copy.deepcopy((scen.orders, scen.inventory, scen.riders))
    simulate(scen, HYPERSPEED)
    assert (scen.orders, scen.inventory, scen.riders) == before   # HyperSpeed run left the scenario untouched
    t1 = simulate(scen, TRADITIONAL)
    t2 = simulate(build_scenario(ScenarioConfig(seed=3, order_count=80)), TRADITIONAL)
    assert json.dumps(t1["orders"], sort_keys=True) == json.dumps(t2["orders"], sort_keys=True)


def test_every_order_has_one_terminal_record_and_ordered_stages(result):
    stages = ["PLACED", "STORE_ASSIGNED", "PICKING", "PACKED", "RIDER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED"]
    ids = {o["id"] for o in result["orders"]}
    for p in (TRADITIONAL, HYPERSPEED):
        recs = result["policies"][p]["orders"]
        assert set(recs) == ids
        for r in recs.values():
            assert r["status"] in ("DELIVERED", "CANCELLED")
            if r["status"] == "DELIVERED":
                ts = [r["stage_t"][s] for s in stages]
                assert ts == sorted(ts), (p, r["id"], ts)


def test_batches_respect_capacity_and_keep_per_order_records(result):
    recs = result["policies"][HYPERSPEED]["orders"]
    batches = {}
    for r in recs.values():
        if r["batch_id"]:
            batches.setdefault(r["batch_id"], []).append(r)
    assert batches, "expected HyperSpeed to batch in a clustered peak"
    for bid, members in batches.items():
        assert 2 <= len(members) <= MAX_BATCH
        assert len({m["delivered_t"] for m in members}) == len(members)   # each order has its own completion time
        assert len({m["rider_id"] for m in members}) == 1
    assert all(r["batch_id"] is None for r in result["policies"][TRADITIONAL]["orders"].values())


def test_rider_speed_is_capped():
    from hs.engine import scenario_points
    from hs.routing import Router
    scen = build_scenario(ScenarioConfig(seed=11, customer_order=JUDGE))
    router = Router(scenario_points(scen))           # same road distances the simulator used
    for p in (TRADITIONAL, HYPERSPEED):
        for leg in simulate(scen, p, router)["legs"]:
            dur = leg["t1"] - leg["t0"]
            if dur > 5:
                kmh = router.km(leg["from"], leg["to"]) / (dur / 3600)
                # leg times are stored rounded to 0.1 s, so allow that much slack
                assert kmh <= MAX_SPEED_KMH * dur / max(1e-9, dur - 0.1) + 1e-9, (p, leg)


def test_judge_order_is_in_both_runs(result):
    assert result["judgeOrderId"] == "YOU-001"
    for p in (TRADITIONAL, HYPERSPEED):
        assert "YOU-001" in result["policies"][p]["orders"]


def test_optimised_picking_never_walks_more():
    items = [{"sku": s, "qty": 1} for s in ["HH01", "DY01", "SN03", "FV02", "BV01"]]
    assert pick_plan(items, optimise=True)["walk_m"] <= pick_plan(items, optimise=False)["walk_m"]


def test_hyperspeed_not_worse_on_reference_scenarios():
    for dist in ("clustered", "balanced"):
        r = run(ScenarioConfig(seed=1, distribution=dist))
        t, h = r["policies"][TRADITIONAL]["kpis"], r["policies"][HYPERSPEED]["kpis"]
        assert h["avgDeliveryMin"] <= t["avgDeliveryMin"]
        assert h["costPerOrder"] <= t["costPerOrder"]


def test_api_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("HS_DB", str(tmp_path / "t.db"))
    import importlib

    import hs.db
    importlib.reload(hs.db)
    import hs.api
    importlib.reload(hs.api)
    from fastapi.testclient import TestClient
    c = TestClient(hs.api.app)
    r = c.post("/api/runs", json={"order_count": 20, "customer_order": JUDGE})
    assert r.status_code == 200
    rid = r.json()["runId"]
    assert c.get(f"/api/runs/{rid}").json()["judgeOrderId"] == "YOU-001"
    assert c.get("/api/runs").json()[0]["runId"] == rid
    assert "avgDeliveryMin" in c.get(f"/api/runs/{rid}/kpis.csv").text
    assert c.post("/api/runs", json={"order_count": 5, "customer_order": {**JUDGE, "lat": 13.2}}).status_code == 422


def test_live_session_math():
    from hs.live import apply, current_t
    st = {"t": 100.0, "wall": 0.0, "playing": False, "speed": 10.0}
    st = apply(st, {"action": "seek", "t": 500})
    assert current_t(st) == 500
    st = apply(st, {"action": "speed", "speed": 30})
    assert st["speed"] == 30 and not st["playing"]
    st = apply(st, {"action": "play"})
    st["wall"] -= 2          # two real seconds later
    assert abs(current_t(st) - 560) < 1


def test_websocket_sync_two_clients(tmp_path, monkeypatch):
    import hs.live
    monkeypatch.setattr(hs.live, "REDIS_URL", "")      # in-memory hub for the test
    hs.live.hub.redis = None
    from fastapi.testclient import TestClient
    import hs.api
    with TestClient(hs.api.app) as c:
        with c.websocket_connect("/api/ws/runs/r1") as a, c.websocket_connect("/api/ws/runs/r1") as b:
            assert a.receive_json()["type"] == "state"
            b.receive_json()
            a.send_json({"action": "seek", "t": 777})
            for ws in (a, b):
                msg = ws.receive_json()
                while msg["type"] != "state" or msg["t"] != 777:
                    msg = ws.receive_json()
                assert msg["t"] == 777


# ---------------------------------------------------------------- disruptions
def _dis(kinds, seed=21):
    return build_scenario(ScenarioConfig(seed=seed, order_count=80, customer_order=JUDGE,
                                         disruptions=[{"type": k} for k in kinds]))


def test_rain_slows_legs_and_adds_orders():
    from hs.engine import scenario_points
    from hs.routing import RAIN_MAX_KMH, Router
    dry = build_scenario(ScenarioConfig(seed=21, order_count=80, customer_order=JUDGE))
    wet = _dis(["rain"])
    assert len(wet.orders) > len(dry.orders)                      # more people order in the rain
    d = wet.disruptions[0]
    router = Router(scenario_points(wet))
    for p in (TRADITIONAL, HYPERSPEED):
        legs = simulate(wet, p, router)["legs"]
        wet_legs = [l for l in legs if l.get("rain")]
        assert wet_legs and all(d["t0"] <= l["t0"] < d["t1"] for l in wet_legs)
        for l in wet_legs:
            dur = l["t1"] - l["t0"]
            if dur > 5:
                kmh = router.km(l["from"], l["to"]) / (dur / 3600)
                # straight-line fallback km can differ slightly from the rain network's own km
                assert kmh <= RAIN_MAX_KMH * 1.15, (p, l)


def test_offline_riders_take_no_new_jobs():
    scen = _dis(["riders"])
    d = scen.disruptions[0]
    assert d["riders"] and all(r["home"] == d["store"] for r in scen.riders if r["id"] in d["riders"])
    for p in (TRADITIONAL, HYPERSPEED):
        res = simulate(scen, p)
        for oid, rec in res["orders"].items():
            ra = rec["stage_t"].get("RIDER_ASSIGNED")
            if ra is not None and d["t0"] <= ra < d["t1"]:
                assert rec["rider_id"] not in d["riders"], (p, oid)


def test_stockout_supplier_late_but_hyperspeed_transfers():
    scen = _dis(["stockout"])
    d = scen.disruptions[0]
    trad = simulate(scen, TRADITIONAL)
    hs = simulate(scen, HYPERSPEED)
    names = {s for s in d["skus"]}
    early = [e for e in trad["events"] if e["type"] == "RESTOCKED" and e.get("meta", {}).get("store") == d["store"]
             and e["t"] < d["t1"] and any(n in e["text"] for n in [__import__("hs.world", fromlist=["x"]).PRODUCT_BY_SKU[k]["name"] for k in names])]
    assert not early                                               # Traditional waits for the supplier
    assert any(e["type"] == "TRANSFER_PLANNED" and e["t"] == d["t0"] for e in hs["events"])
    # nobody gets a silently incomplete bag: missing items are always reported at checkout
    for res in (trad, hs):
        for rec in res["orders"].values():
            assert set(rec["missing"]) == set(rec["stages"]["STORE_ASSIGNED"]["missing"])


def test_hyperspeed_refills_a_shelf_that_starts_empty():
    # A shelf empty from the start gets no reservations, so only demand that *found* it empty can
    # trigger a refill. HyperSpeed must notice it; Traditional (reorders on hitting zero) does not.
    scen = build_scenario(ScenarioConfig(seed=5, order_count=100))
    sku = max(_ordered_counts(scen), key=lambda kv: kv[1])[0]
    for sid in scen.inventory:
        scen.inventory[sid][sku] = 0 if sid == "S2" else scen.inventory[sid][sku]
    hs = simulate(scen, HYPERSPEED)
    assert any(e["type"] == "RESTOCKED" and e.get("meta", {}).get("store") == "S2" and _sku_name(sku) in e["text"]
               for e in hs["events"])


def _ordered_counts(scen):
    counts = {}
    for o in scen.orders:
        for i in o["items"]:
            counts[i["sku"]] = counts.get(i["sku"], 0) + 1
    return counts.items()


def _sku_name(sku):
    from hs.world import PRODUCT_BY_SKU
    return PRODUCT_BY_SKU[sku]["name"]
