"""30-second demo of the what-if MCP tools, through the real MCP protocol (in-process client <-> server).

Needs only the simulator running (compare/dev.sh). No database, no tokens.

    cd mcp_server && ../.venv/bin/python scripts/demo_whatif.py            # all four hard situations
    cd mcp_server && ../.venv/bin/python scripts/demo_whatif.py riders     # one, with its example order
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp import Client  # noqa: E402

from syncdispatch_mcp.config import load_config  # noqa: E402
from syncdispatch_mcp.server import build_server  # noqa: E402

B, D, G, R, X = "\033[1m", "\033[2m", "\033[32m", "\033[31m", "\033[0m"


def row(m: dict) -> str:
    colour = G if m["verdict"] == "better" else R if m["verdict"] == "worse" else D
    ch = m["change"]
    return (f"  {m['label']:<22}{m['traditional']:>9} {m['unit']:<7}-> {B}{m['syncdispatch']:>7}{X} {m['unit']:<7}"
            f"{colour}{'' if ch is None else f'{ch:+.1f}':>8}{X}")


async def call(c: Client, tool: str, **args) -> dict:
    print(f"{D}> {tool}({', '.join(f'{k}={v!r}' for k, v in args.items())}){X}")
    r = await c.call_tool(tool, args)
    if r.is_error:
        sys.exit(f"{R}{r.content[0].text}{X}")
    return r.structured_content


async def main(cases: list[str]) -> None:
    cfg = load_config()
    cfg = cfg.__class__(**{**cfg.__dict__, "audit_log": Path(tempfile.mkdtemp()) / "audit.jsonl"})
    async with Client(build_server(cfg, http_auth=False)) as c:
        print(f"{B}SyncDispatch MCP: {len((await c.list_tools()).tools)} tools{X}  {D}simulator {cfg.sim_api_url}{X}\n")
        for case in cases:
            out = await call(c, "run_stress_test", case=case)
            w = out["window"]
            print(f"{B}{out['label']}{X}  {D}orders placed min {w['from_min']:.0f}-{w['to_min']:.0f}, same orders and riders{X}")
            for m in out["scorecard"][:4] + [m for m in out["scorecard"] if m["metric"] == "etaErrMin"]:
                print(row(m))
            moved = max(out["minutes_by_stage"], key=lambda m: abs(m["change"] or 0))
            print(f"  {D}biggest change in minutes: {moved['label'].lower()} {moved['traditional']} -> {moved['syncdispatch']}{X}")
            if len(cases) == 1 and out["example_order"]:
                ex = out["example_order"]
                for side in ("traditional", "syncdispatch"):
                    s = ex[side]
                    print(f"  {B}{side:<13}{X}{s['store']} {s['store_km']} km, rider {s['rider']}, promised "
                          f"{s['promised_min']} min, took {s['took_min']} min\n  {D}{'':<13}{s['why_rider']}{X}")
                for line in out["system_moves"]["log"][:3]:
                    print(f"  {D}{line}{X}")
            print(f"  {D}{out['links'].get('story', '')}{X}\n")
        q = await call(c, "quote_price", stores=150, orders_per_store_per_day=2140)
        m = q["monthly"]
        print(f"{B}150 stores x 2,140 orders/day{X}: INR {m['price_per_store_inr']:,} a store, INR {m['fee_inr_with_gst']:,}/month "
              f"with GST; saves INR {m['rider_cost_saved_low_inr']:,} to {m['rider_cost_saved_high_inr']:,} in rider cost.  "
              f"{D}(proposed prices, simulated savings){X}")
        print(f"\n{D}All figures: simulated hours of synthetic Bengaluru orders, not field data.{X}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or ["rush", "rain", "riders", "stockout"]))
