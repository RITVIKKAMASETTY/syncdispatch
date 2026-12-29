"""LIVE end-to-end tests: official MCP client -> Streamable HTTP -> SyncDispatch MCP server -> backend API -> PostgreSQL /
Redis / OSRM. Uses the local demo database (synthetic data). Each test creates its own orders through the normal customer
checkout API and puts its own riders on duty.

Run with the backend's automatic dispatch worker STOPPED (manual dispatch), otherwise it may offer the test's orders to
the test's riders first; see mcp_server/README.md. The database-failure test pauses the Postgres container briefly.
"""
from __future__ import annotations

import os
import subprocess
import uuid

import anyio
import httpx
import httpx2
import pytest
from mcp import Client

from syncdispatch_mcp.backend import Backend
from syncdispatch_mcp.config import load_config
from syncdispatch_mcp.server import build_server

pytestmark = [pytest.mark.live, pytest.mark.anyio]
CFG = load_config()
MCP_URL = f"http://127.0.0.1:{CFG.port}/mcp"
API = CFG.api_url


def _up() -> bool:
    try:
        r = httpx.get(f"http://127.0.0.1:{CFG.port}/healthz", timeout=3)
        return r.status_code == 200 and r.json().get("backend") == "ok"  # the simulator alone is not enough here
    except httpx.HTTPError:
        return False


if not _up():
    pytest.skip("MCP server / backend not running", allow_module_level=True)


class Bearer(httpx2.Auth):
    def __init__(self, token: str):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


def mcp(token: str) -> Client:
    return Client(MCP_URL, auth=Bearer(token), mode="legacy")


# ---------------------------------------------------------------- test data through the PUBLIC backend API

def _login(c: httpx.Client, role: str, sid: str) -> dict:
    r = c.post("/api/v1/auth/demo-login", json={"role": role, "subject_id": sid})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def new_orders(n: int, customer="C09") -> list[str]:
    out = []
    with httpx.Client(base_url=API, timeout=30) as c:
        h = _login(c, "customer", customer)
        locs = c.get("/api/v1/customer/locations", headers=h).json()
        items = c.get("/api/v1/customer/catalog", headers=h, params={"limit": 20}).json()["items"]
        for i in range(n):
            body = {"location_id": locs[i % len(locs)]["id"], "missing_item_mode": "SEND_REST",
                    "items": [{"sku": items[i % len(items)]["sku"], "qty": 1}]}
            r = c.post("/api/v1/customer/checkout/hold", json=body, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
            assert r.status_code == 201, r.text
            oid = r.json()["id"]
            r = c.post(f"/api/v1/customer/orders/{oid}/confirm", headers={**h, "Idempotency-Key": uuid.uuid4().hex})
            assert r.status_code == 200, r.text
            out.append(oid)
    return out


def riders_on_duty(*ids: str) -> None:
    with httpx.Client(base_url=API, timeout=30) as c:
        for rid in ids:
            h = _login(c, "rider", rid)
            st = c.get("/api/v1/rider/me", headers=h).json()["rider"]["status"]
            if st == "OFF_DUTY":
                assert c.post("/api/v1/rider/duty/on", headers={**h, "Idempotency-Key": uuid.uuid4().hex}).status_code == 200


def idle_riders(n: int) -> list[str]:
    """n riders that are idle now: reuse idle ones, else put off-duty riders on duty."""
    with httpx.Client(base_url=API, timeout=30) as c:
        subs = c.get("/api/v1/auth/demo-subjects").json()["riders"]
    idle = [r["id"] for r in subs if r["detail"] == "IDLE"]
    off = [r["id"] for r in subs if r["detail"] == "OFF_DUTY"]
    pick = (idle + off)[:n]
    riders_on_duty(*[r for r in pick if r in off])
    assert len(pick) == n, "not enough riders left in the demo database"
    return pick


def sc(result) -> dict:
    assert not result.is_error, result.content[0].text if result.content else result
    return result.structured_content


# ---------------------------------------------------------------- transport + authentication

def test_rejects_missing_and_wrong_tokens():
    r = httpx.post(MCP_URL, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]
    r = httpx.post(MCP_URL, json={}, headers={"Authorization": "Bearer sdm_wrong"})
    assert r.status_code == 401
    meta = httpx.get(f"http://127.0.0.1:{CFG.port}/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"].endswith("/mcp") and "dispatch:read" in meta.get("scopes_supported", ["dispatch:read"])
    r = httpx.post(MCP_URL, json={}, headers={"Authorization": "Bearer sdm_x", "Host": "evil.example"})
    assert r.status_code in (401, 421)  # never served for a foreign Host (DNS rebinding protection)


async def test_initialise_and_discover_over_http(tokens):
    async with mcp(tokens["local-admin"]) as c:
        assert c.server_info.name == "syncdispatch"
        names = {t.name for t in (await c.list_tools()).tools}
        assert len(names) == 13 and "assign_rider" in names
        assert len((await c.list_prompts()).prompts) == 4


async def test_read_only_client_cannot_assign(tokens):
    oid, = new_orders(1)
    async with mcp(tokens["local-readonly"]) as c:
        assert sc(await c.call_tool("get_order_details", {"order_id": oid}))["order_id"] == oid
        r = await c.call_tool("assign_rider", {"order_id": oid, "rider_id": "R01"})
        assert r.is_error and "dispatch:assign" in r.content[0].text


# ---------------------------------------------------------------- every tool on real data

async def test_every_read_tool_returns_real_data(tokens):
    oids = new_orders(2)
    rid, = idle_riders(1)
    async with mcp(tokens["local-admin"]) as c:
        pend = sc(await c.call_tool("get_pending_orders", {"limit": 200}))
        assert set(oids) <= {o["order_id"] for o in pend["orders"]}
        act = sc(await c.call_tool("get_active_orders", {"limit": 200}))
        assert set(oids) <= {o["order_id"] for o in act["orders"]}
        d = sc(await c.call_tool("get_order_details", {"order_id": oids[0]}))
        assert d["status"] == "CONFIRMED" and d["timeline"][0]["at"] and "delivery_label" not in d
        av = sc(await c.call_tool("get_available_riders", {}))
        assert rid in {r["rider_id"] for r in av["riders"]}
        rd = sc(await c.call_tool("get_rider_details", {"rider_id": rid}))
        assert rd["available"] and rd["location"]["point_id"]
        eta = sc(await c.call_tool("calculate_delivery_eta", {"order_id": oids[0]}))
        assert eta["kind"] == "estimate" and eta["estimated_eta_at"] and eta["components"]["route_source"]
        pr = sc(await c.call_tool("predict_delivery_eta", {"order_id": oids[0]}))
        assert pr["kind"] == "prediction" and pr["model"]["validated"] is False
        rec = sc(await c.call_tool("recommend_best_rider", {"order_id": oids[0]}))
        assert rec["candidates_evaluated"] >= 1 and rec["reasoning"]
        assert rec["recommended"] is None or rec["recommended"]["allowed"]
        plan = sc(await c.call_tool("optimise_routes", {}))
        assert plan["dry_run"] and plan["waiting_orders"] >= 2 and plan["why_selected"]
        dl = sc(await c.call_tool("detect_delayed_orders", {}))
        assert dl["open_orders_checked"] >= 2
        m = sc(await c.call_tool("get_dispatch_metrics", {"window_min": 60}))
        assert m["metrics"]["orders_processed"] >= 2
        cmp_ = sc(await c.call_tool("compare_dispatch_performance", {"baseline": "previous_window"}))
        assert cmp_["comparison"] and cmp_["summary"]
        cmp_p = sc(await c.call_tool("compare_dispatch_performance", {"baseline": "policy"}))
        assert cmp_p["baseline"] == "policy"
        r = await c.read_resource("syncdispatch://config/dispatch")
        assert "safety_limits" in r.contents[0].text
        r = await c.read_resource(f"syncdispatch://orders/{oids[0]}")
        assert oids[0] in r.contents[0].text


async def test_missing_order_and_unavailable_rider(tokens):
    oid, = new_orders(1)
    async with mcp(tokens["local-admin"]) as c:
        r = await c.call_tool("get_order_details", {"order_id": str(uuid.uuid4())})
        assert r.is_error and "ORDER_NOT_FOUND" in r.content[0].text
        r = await c.call_tool("get_rider_details", {"rider_id": "R99"})
        assert r.is_error and "RIDER_NOT_FOUND" in r.content[0].text
        r = await c.call_tool("assign_rider", {"order_id": oid, "rider_id": "R30"})  # off duty
        assert r.is_error and "RIDER_NOT_AVAILABLE" in r.content[0].text


# ---------------------------------------------------------------- the write path

async def test_assign_rider_two_steps_updates_the_database(tokens):
    oid, = new_orders(1)
    rid, = idle_riders(1)
    async with mcp(tokens["local-admin"]) as c:
        prev = sc(await c.call_tool("assign_rider", {"order_id": oid, "rider_id": rid}))
        assert prev["stage"] == "preview" and prev["can_assign"] and prev["confirm_token"]
        before = sc(await c.call_tool("get_order_details", {"order_id": oid}))
        assert before["assignment"] is None  # preview changed nothing
        done = sc(await c.call_tool("assign_rider", {"order_id": oid, "rider_id": rid,
                                                     "confirm_token": prev["confirm_token"]}))
        assert done["stage"] == "assigned" and done["assigned"] and done["assignment_status"] == "OFFERED"
        # retrying the same confirmed call is idempotent (same Idempotency-Key -> stored response)
        again = sc(await c.call_tool("assign_rider", {"order_id": oid, "rider_id": rid,
                                                      "confirm_token": prev["confirm_token"]}))
        assert again["assignment_id"] == done["assignment_id"]
        after = sc(await c.call_tool("get_order_details", {"order_id": oid}))
        assert after["assignment"]["rider_id"] == rid
        assert [h["policy"] for h in after["assignment_history"]] == ["manual_ops"]
        rider = sc(await c.call_tool("get_rider_details", {"rider_id": rid}))
        assert rider["status"] == "BUSY" and oid in rider["workload"]["active_order_ids"]
        # duplicate: the order already has an active assignment
        other, = idle_riders(1)
        r = await c.call_tool("assign_rider", {"order_id": oid, "rider_id": other})
        assert r.is_error and "ORDER_ALREADY_ASSIGNED" in r.content[0].text


async def test_concurrent_assignment_through_mcp_has_one_winner(tokens):
    oid, = new_orders(1)
    r1, r2 = idle_riders(2)
    async with mcp(tokens["local-admin"]) as a, mcp(tokens["local-admin"]) as b:
        t1 = sc(await a.call_tool("assign_rider", {"order_id": oid, "rider_id": r1}))["confirm_token"]
        t2 = sc(await b.call_tool("assign_rider", {"order_id": oid, "rider_id": r2}))["confirm_token"]
        results = {}

        async def go(cl, rid, tok):
            results[rid] = await cl.call_tool("assign_rider", {"order_id": oid, "rider_id": rid, "confirm_token": tok})
        async with anyio.create_task_group() as tg:
            tg.start_soon(go, a, r1, t1)
            tg.start_soon(go, b, r2, t2)
        ok = [rid for rid, r in results.items() if not r.is_error]
        assert len(ok) == 1, {k: v.content[0].text for k, v in results.items()}
        loser = (set(results) - set(ok)).pop()
        assert "ORDER_ALREADY_ASSIGNED" in results[loser].content[0].text or "CONTENDED" in results[loser].content[0].text
        d = sc(await a.call_tool("get_order_details", {"order_id": oid}))
        assert d["assignment"]["rider_id"] == ok[0] and len(d["assignment_history"]) == 1


# ---------------------------------------------------------------- failures (real, not simulated)

async def test_backend_unreachable_gives_a_safe_error(tmp_path):
    cfg = load_config()
    be = Backend("http://127.0.0.1:1", cfg.service_token, 2.0)  # nothing listens on port 1
    srv = build_server(cfg.__class__(**{**cfg.__dict__, "audit_log": tmp_path / "a.jsonl"}), be, http_auth=False)
    async with Client(srv) as c:
        r = await c.call_tool("get_active_orders", {})
    assert r.is_error and "BACKEND_UNREACHABLE" in r.content[0].text and "hss_" not in r.content[0].text


async def test_rate_limit_against_the_real_backend(tmp_path):
    cfg = load_config()
    srv = build_server(cfg.__class__(**{**cfg.__dict__, "rate_limit_per_min": 3, "audit_log": tmp_path / "a.jsonl"}),
                       http_auth=False)
    async with Client(srv) as c:
        res = [await c.call_tool("get_available_riders", {}) for _ in range(4)]
    assert [r.is_error for r in res] == [False, False, False, True]
    assert "Rate limit" in res[3].content[0].text


async def test_routing_api_failure_falls_back(tokens):
    oid, = new_orders(1)
    idle_riders(1)
    with httpx.Client(base_url=API, timeout=30) as c:
        h = _login(c, "ops", "ops")

        def fault(mode):
            r = c.post("/api/v1/ops/dev/routing-fault", json={"mode": mode}, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
            assert r.status_code == 200, r.text
        fault("fail")
        try:
            async with mcp(tokens["local-admin"]) as m:
                rec = sc(await m.call_tool("recommend_best_rider", {"order_id": oid}))
            sources = {x["route_source"] for x in [rec["recommended"], *rec["alternatives"]] if x}
            assert sources and sources <= {"matrix", "cache"}  # live OSRM failed: saved road matrix used
        finally:
            fault("none")


async def test_database_outage_returns_an_error_not_data(tokens):
    if os.environ.get("SKIP_DB_OUTAGE"):
        pytest.skip("SKIP_DB_OUTAGE set")
    subprocess.run(["docker", "pause", "hyperspeed-postgres-1"], check=True, capture_output=True)
    try:
        async with mcp(tokens["local-admin"]) as c:
            r = await c.call_tool("get_active_orders", {})
        assert r.is_error
        assert any(code in r.content[0].text for code in ("BACKEND_TIMEOUT", "BACKEND_ERROR", "ERROR"))
        assert "psycopg" not in r.content[0].text and "password" not in r.content[0].text.lower()
    finally:
        subprocess.run(["docker", "unpause", "hyperspeed-postgres-1"], check=True, capture_output=True)
    await anyio.sleep(2)
    async with mcp(tokens["local-admin"]) as c:  # recovers once the database is back
        assert not (await c.call_tool("get_active_orders", {"limit": 1})).is_error
