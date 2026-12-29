"""What-if tools (simulator). No network: the simulator API is an httpx MockTransport with small test-only payloads
in the simulator's real response shapes. The live check against compare/dev.sh is in test_sim_live.py."""
from __future__ import annotations

import httpx
import pytest
from mcp import Client

from syncdispatch_mcp import sim as SIM
from syncdispatch_mcp.config import Config
from syncdispatch_mcp.server import build_server

pytestmark = pytest.mark.anyio


def _window(avg, on_time, rider_wait, cross):
    return {"orders": 40, "delivered": 40, "cancelled": 0, "avgMin": avg, "p90Min": avg * 1.8, "onTimePct": on_time,
            "late": 10, "etaErrMin": 3.0, "stages": {"queue": 1.0, "pick": 2.5, "rider": rider_wait, "ride": 10.0},
            "decisions": {"storeNotNearest": 0, "crossStoreRiders": cross, "batchedOrders": 0, "substitutions": 0,
                          "missingItems": 0}}


def _side(store, rider, took, cross):
    return {"store": store, "nearest": "Ulsoor", "storeKm": 2.1, "rider": rider, "crossStore": cross, "etaMin": 20.0,
            "totalMin": took, "stages": {"queue": 0.5, "pick": 2.0, "rider": took - 12.5, "ride": 10.0},
            "storeReason": "why store", "riderReason": "why rider", "substitutions": [], "missing": []}


CONDITION = {
    "case": "riders", "label": "Rider shortage", "seed": 7, "window": [20, 55], "routing": "osrm", "rainRouting": None,
    "setup": {"orders": 100, "riders": 40, "demand": "peak", "distribution": "clustered",
              "stores": [{"id": "S2", "name": "Ulsoor", "riders": 13, "pickers": 4}]},
    "disruptions": [{"type": "riders", "t0": 1200.0, "t1": 3300.0, "label": "Rider shortage", "detail": "7 of 13 log off"}],
    "policies": {"TRADITIONAL": {"window": _window(28.0, 30.0, 12.7, 0),
                                 "events": {"transfers": 0, "restocks": 3, "repositions": 0, "batches": 0}, "log": []},
                 "HYPERSPEED": {"window": _window(21.0, 50.0, 7.8, 26),
                                "events": {"transfers": 0, "restocks": 9, "repositions": 22, "batches": 4},
                                "log": [{"t": 1457.1, "type": "REPOSITION", "text": "R04 heads to Ulsoor."}]}},
    "example": {"orderId": "O0042", "placedMin": 31.0, "items": ["1 x Milk"],
                "TRADITIONAL": _side("Ulsoor", "R30", 34.0, False), "HYPERSPEED": _side("Ulsoor", "R04", 15.0, True)},
    "diffs": [5.0, 0.2, -1.0, 12.0],
}


@pytest.fixture
def sim_calls():
    return []


@pytest.fixture
def server(tmp_path, sim_calls):
    def handler(req: httpx.Request):
        sim_calls.append((req.method, req.url.path, str(req.url.query, "ascii"), req.content))
        if req.url.path == "/api/conditions/riders":
            return httpx.Response(200, json=CONDITION)
        if req.url.path == "/api/runs":
            return httpx.Response(422, json={"detail": [{"loc": ["body", "riders"], "msg": "too few"}]})
        return httpx.Response(500, json={"detail": "Traceback secret"})
    # No service token: the live dispatch platform is not configured, the simulator tools must still work.
    cfg = Config(api_url="http://backend.test", service_token="", audit_log=tmp_path / "a.jsonl",
                 sim_web_url="http://web.test")
    sim = SIM.SimBackend("http://sim.test", transport=httpx.MockTransport(handler))
    return build_server(cfg, http_auth=False, sim=sim)


async def test_stress_test_compares_both_systems_with_links(server, sim_calls):
    async with Client(server) as c:
        r = await c.call_tool("run_stress_test", {"case": "riders", "seed": 7})
    assert not r.is_error, r.content
    out = r.structured_content
    assert sim_calls[0][:3] == ("GET", "/api/conditions/riders", "seed=7")
    avg = next(m for m in out["scorecard"] if m["metric"] == "avgMin")
    assert (avg["traditional"], avg["syncdispatch"], avg["change"], avg["verdict"]) == (28.0, 21.0, -7.0, "better")
    on_time = next(m for m in out["scorecard"] if m["metric"] == "onTimePct")
    assert on_time["change"] == 20.0 and on_time["verdict"] == "better"  # higher is better here
    wait = next(m for m in out["minutes_by_stage"] if m["metric"] == "rider")
    assert wait["traditional"] == 12.7 and wait["syncdispatch"] == 7.8
    cross = next(d for d in out["decisions"] if "another store" in d["label"])
    assert (cross["traditional"], cross["syncdispatch"]) == (0, 26)
    assert out["system_moves"]["log"] == ["min 24: R04 heads to Ulsoor."]
    assert out["example_order"]["syncdispatch"]["rider_from_other_store"] is True
    assert out["per_order"] == {"orders": 4, "faster_with_syncdispatch": 2, "slower_with_syncdispatch": 1,
                                "within_half_a_minute": 1}
    assert out["links"]["story"] == "http://web.test/story/riders?seed=7"
    assert "SIMULATED" in out["data_notice"]


async def test_invalid_what_if_inputs_never_reach_the_simulator(server, sim_calls):
    async with Client(server) as c:
        for tool, args in [("run_stress_test", {"case": "snow"}),
                           ("run_stress_test", {"case": "rain", "seed": -1}),
                           ("simulate_what_if", {"riders": 1}),
                           ("simulate_what_if", {"stockout_store": "S9"}),
                           ("simulate_what_if", {"rain": True, "rain_from_min": 40, "rain_to_min": 20}),
                           ("plan_tomorrow", {"rain": "monsoon"}),
                           ("quote_price", {"stores": 0, "orders_per_store_per_day": 100})]:
            r = await c.call_tool(tool, args)
            assert r.is_error, (tool, args)
    assert sim_calls == []


async def test_simulator_errors_are_meaningful_and_hide_internals(server):
    async with Client(server) as c:
        r = await c.call_tool("simulate_what_if", {"riders": 30})
        assert r.is_error and "SIM_REJECTED" in r.content[0].text and "riders: too few" in r.content[0].text
        r = await c.call_tool("plan_tomorrow", {})
        assert r.is_error and "SIM_ERROR" in r.content[0].text and "Traceback" not in r.content[0].text
        # the live dispatch tools say plainly that the platform is not configured
        r = await c.call_tool("get_active_orders", {})
        assert r.is_error and "BACKEND_NOT_CONFIGURED" in r.content[0].text


async def test_unreachable_simulator_says_how_to_start_it(tmp_path):
    def down(req):
        raise httpx.ConnectError("refused", request=req)
    cfg = Config(api_url="http://x", service_token="", audit_log=tmp_path / "a.jsonl")
    srv = build_server(cfg, http_auth=False, sim=SIM.SimBackend("http://sim.test", transport=httpx.MockTransport(down)))
    async with Client(srv) as c:
        r = await c.call_tool("run_stress_test", {"case": "rain"})
    assert r.is_error and "SIM_UNREACHABLE" in r.content[0].text and "compare/dev.sh" in r.content[0].text


def test_what_if_disruptions_are_built_from_plain_options():
    assert SIM.disruptions_for(rain=False, rain_from_min=None, rain_to_min=None, riders_offline_share=0,
                               riders_offline_store=None, stockout_store=None) == []
    assert SIM.disruptions_for(rain=True, rain_from_min=10, rain_to_min=None, riders_offline_share=0.5,
                               riders_offline_store="S2", stockout_store="S1") == [
        {"type": "rain", "start_min": 10}, {"type": "riders", "share": 0.5, "store": "S2"},
        {"type": "stockout", "store": "S1"}]


def test_metric_verdicts_respect_direction():
    assert SIM.metric_row("x", "x", "min", True, 30, 20)["verdict"] == "better"
    assert SIM.metric_row("x", "x", "%", False, 30, 20)["verdict"] == "worse"
    assert SIM.metric_row("x", "x", "%", False, 30, 30)["verdict"] == "same"
    assert SIM.metric_row("x", "x", "%", False, None, 30)["change"] is None


def test_quote_matches_the_web_calculator():
    # compare/frontend/src/lib/pricing.ts: 22,000 a store at 50 stores, 17,500 at 150, 12,000 at 500
    assert [SIM.price_per_store(n) for n in (1, 50, 100, 150, 300, 500, 2000)] == [
        22_000, 22_000, 19_750, 17_500, 15_143, 12_000, 12_000]
    fees = [n * SIM.price_per_store(n) for n in range(1, 2001)]
    assert fees == sorted(fees)  # one more store never lowers the total bill
    q = SIM.quote(150, 2140)
    m = q["monthly"]
    assert m["orders"] == 150 * 2140 * 30
    assert m["fee_inr_before_gst"] == 2_625_000
    assert m["gst_inr"] == 472_500 and m["fee_inr_with_gst"] == 3_097_500
    assert (m["rider_cost_saved_low_inr"], m["rider_cost_saved_high_inr"]) == (30_000_000, 60_000_000)
    assert m["you_keep_low_inr"] == 30_000_000 - 2_625_000
    assert SIM.quote(1, 100)["monthly"]["you_keep_low_inr"] < 0  # very quiet store: the fee is more than the saving
