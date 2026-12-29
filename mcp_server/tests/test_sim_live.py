"""What-if tools against the REAL simulator (compare/dev.sh on SIM_API_URL). Skipped when it is not running."""
from __future__ import annotations

import httpx
import pytest
from mcp import Client

from syncdispatch_mcp.config import Config, load_config
from syncdispatch_mcp.server import build_server

pytestmark = [pytest.mark.anyio, pytest.mark.live]
SIM_URL = load_config().sim_api_url

try:
    _up = httpx.get(f"{SIM_URL}/api/health", timeout=3).status_code == 200
except httpx.HTTPError:
    _up = False
if not _up:
    pytest.skip(f"simulator not running at {SIM_URL}", allow_module_level=True)


@pytest.fixture
def server(tmp_path):
    return build_server(Config(api_url="http://127.0.0.1:1", service_token="", audit_log=tmp_path / "a.jsonl",
                               sim_api_url=SIM_URL), http_auth=False)


@pytest.mark.parametrize("case", ["rush", "rain", "riders", "stockout"])
async def test_every_condition_runs_both_systems_on_the_same_orders(server, case):
    async with Client(server) as c:
        r = await c.call_tool("run_stress_test", {"case": case})
    assert not r.is_error, r.content
    out = r.structured_content
    orders = {m["metric"]: m for m in out["scorecard"]}
    assert orders["avgMin"]["traditional"] > 0 and orders["avgMin"]["syncdispatch"] > 0
    traditional_moves = {d["label"]: d["traditional"] for d in out["decisions"]}
    assert traditional_moves["Orders carried by a rider from another store"] == 0  # Traditional never does this
    assert out["links"]["story"].endswith(f"/story/{case}")


async def test_what_if_and_quote(server):
    async with Client(server) as c:
        r = await c.call_tool("simulate_what_if", {"orders": 80, "riders": 30, "seed": 3})
        assert not r.is_error, r.content
        assert r.structured_content["run_id"].startswith("run-")
        r = await c.call_tool("quote_price", {"stores": 3, "orders_per_store_per_day": 500})
        assert not r.is_error
