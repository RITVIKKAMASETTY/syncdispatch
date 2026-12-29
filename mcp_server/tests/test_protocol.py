"""MCP protocol tests in-process (official SDK client <-> server). The backend is a MockTransport (test-only)."""
from __future__ import annotations

import httpx
import pytest
from mcp import Client

from syncdispatch_mcp.backend import Backend
from syncdispatch_mcp.config import Config
from syncdispatch_mcp.server import build_server
from syncdispatch_mcp.sim import SimBackend

pytestmark = pytest.mark.anyio  # async tests run on asyncio (AnyIO plugin, installed with the SDK)

TOOLS = {"get_active_orders", "get_order_details", "get_pending_orders", "get_available_riders", "get_rider_details",
         "assign_rider", "optimise_routes", "calculate_delivery_eta", "predict_delivery_eta", "detect_delayed_orders",
         "recommend_best_rider", "get_dispatch_metrics", "compare_dispatch_performance",
         "run_stress_test", "simulate_what_if", "plan_tomorrow", "stock_plan_tomorrow", "quote_price"}
OID = "8046eb3f-4a50-4d3a-92c9-b4e706a04969"


@pytest.fixture
def calls():
    return []


@pytest.fixture
def server(tmp_path, calls):
    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        if req.url.path.endswith("/assign/preview"):
            return httpx.Response(409, json={"error": {"code": "RIDER_NOT_AVAILABLE",
                                                       "message": "Rider R05 is not available: status is OFF_DUTY."}})
        if req.url.path.endswith("/riders"):
            return httpx.Response(200, json={"generated_at": "t", "scope": "available", "total": 0, "returned": 0,
                                             "status_counts": {"IDLE": 0}, "riders": [], "data_notice": "synthetic",
                                             "unexpected_internal_field": "must not leak"})
        return httpx.Response(500, json={"error": {"code": "ERROR", "message": "boom"}})
    cfg = Config(api_url="http://backend.test", service_token="hss_t", audit_log=tmp_path / "audit.jsonl")
    be = Backend(cfg.api_url, cfg.service_token, 2.0, transport=httpx.MockTransport(handler))
    sim = SimBackend("http://sim.test", transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    return build_server(cfg, be, http_auth=False, sim=sim)


async def test_initialise_and_discover_tools_resources_prompts(server):
    async with Client(server) as c:
        assert c.server_info.name == "syncdispatch"
        assert "SYNTHETIC" in (c.instructions or "")
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert set(tools) == TOOLS
        for t in tools.values():
            assert t.description and len(t.description) > 60, t.name
            assert t.output_schema and t.output_schema.get("type") == "object", t.name
            assert t.annotations is not None
        assert tools["assign_rider"].annotations.read_only_hint is False
        assert all(tools[n].annotations.read_only_hint for n in TOOLS - {"assign_rider"})
        assert "confirm_token" in tools["assign_rider"].input_schema["properties"]
        res = {str(r.uri) for r in (await c.list_resources()).resources}
        assert res == {"syncdispatch://config/dispatch", "syncdispatch://metrics/last-hour",
                       "syncdispatch://riders/available", "syncdispatch://orders/active"}
        tmpl = {t.uri_template for t in (await c.list_resource_templates()).resource_templates}
        assert tmpl == {"syncdispatch://orders/{order_id}", "syncdispatch://riders/{rider_id}"}
        prompts = {p.name for p in (await c.list_prompts()).prompts}
        assert prompts == {"dispatch_performance_analysis", "daily_delivery_analysis", "delayed_order_investigation",
                           "rider_allocation_recommendations", "stress_test_briefing", "evening_readiness",
                           "rider_shortage_what_if"}
        p = await c.get_prompt("delayed_order_investigation", {"grace_minutes": "5"})
        assert "detect_delayed_orders(grace_min=5)" in p.messages[0].content.text


@pytest.mark.parametrize("tool,args", [
    ("get_order_details", {"order_id": "not-a-uuid"}),
    ("get_order_details", {}),
    ("get_rider_details", {"rider_id": "R01; DROP TABLE riders"}),
    ("get_active_orders", {"limit": 0}),
    ("get_active_orders", {"limit": 10_000}),
    ("get_dispatch_metrics", {"window_min": 1}),
    ("compare_dispatch_performance", {"baseline": "yesterday"}),
    ("detect_delayed_orders", {"grace_min": -1}),
    ("assign_rider", {"order_id": OID, "rider_id": "R01", "confirm_token": "short"}),
])
async def test_invalid_inputs_are_rejected_before_the_backend(server, calls, tool, args):
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
    assert r.is_error
    assert calls == []  # never reached the backend


async def test_backend_errors_become_meaningful_tool_errors(server):
    async with Client(server) as c:
        r = await c.call_tool("assign_rider", {"order_id": OID, "rider_id": "R05"})
        assert r.is_error and "RIDER_NOT_AVAILABLE" in r.content[0].text and "OFF_DUTY" in r.content[0].text
        r = await c.call_tool("get_order_details", {"order_id": OID})
        assert r.is_error and "boom" not in r.content[0].text  # 5xx detail is not passed on


async def test_structured_output_drops_undeclared_fields(server):
    async with Client(server) as c:
        r = await c.call_tool("get_available_riders", {})
    assert not r.is_error
    assert r.structured_content["total"] == 0
    assert "unexpected_internal_field" not in str(r.structured_content)


async def test_tool_calls_are_audited_without_secrets(server, tmp_path):
    async with Client(server) as c:
        await c.call_tool("get_available_riders", {})
        await c.call_tool("assign_rider", {"order_id": OID, "rider_id": "R05", "confirm_token": "c" * 30})
    lines = (tmp_path / "audit.jsonl").read_text().splitlines()
    assert any('"tool":"get_available_riders"' in x and '"outcome":"ok"' in x for x in lines)
    assert "c" * 30 not in "".join(lines) and "[redacted]" in "".join(lines)


def test_http_server_refuses_to_start_without_clients(tmp_path):
    cfg = Config(api_url="http://x", service_token="hss_t", audit_log=tmp_path / "a.jsonl")
    with pytest.raises(RuntimeError):
        build_server(cfg, http_auth=True)
