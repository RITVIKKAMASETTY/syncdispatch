"""Run one scenario through both policies and assemble the payload the UI plays back."""
from __future__ import annotations

import time
import uuid

from . import eta_model
from .engine import HYPERSPEED, TRADITIONAL, rain_windows, scenario_points, simulate
from .routing import RAIN_MAX_KMH, RAIN_OSRM_URL, TRAFFIC_FACTOR, Router, _route_shape, attach_shapes, osrm_available
from .metrics import compare, kpis, timeline
from .scenario import ScenarioConfig, build_scenario
from .world import BBOX, HANDOFF_S, PICKUP_S, ROAD_FACTOR, SLA_MIN, SPEED_KMH, W

POLICY_VERSION = "compare-1"


def run(cfg: ScenarioConfig) -> dict:
    scen = build_scenario(cfg)
    t_route = time.perf_counter()
    router = Router(scenario_points(scen))       # one road table, read-only, shared by both policies
    rain_router = None
    if rain_windows(scen) and router.mode == "osrm" and osrm_available(RAIN_OSRM_URL):
        rain_router = Router(scenario_points(scen), url=RAIN_OSRM_URL, max_kmh=RAIN_MAX_KMH)
    route_s = time.perf_counter() - t_route
    out = {"runId": "run-" + uuid.uuid4().hex[:10], "createdAt": time.time(), "policyVersion": POLICY_VERSION,
           "config": cfg.to_dict(), "judgeOrderId": scen.judge_order_id,
           "world": {"stores": scen.stores, "bbox": BBOX, "riders": scen.riders, "products": W.products,
                     "layout": _layout_json(W.layout_for())},
           "assumptions": {"roadFactor": ROAD_FACTOR, "speedKmh": SPEED_KMH, "pickupS": PICKUP_S,
                           "handoffS": HANDOFF_S, "slaMin": SLA_MIN, "etaModel": eta_model.model_info(),
                           "routing": router.mode,
                           "rainRouting": ("osrm-rain" if rain_router else "dry x 1.4") if rain_windows(scen) else None,
                           "trafficFactor": TRAFFIC_FACTOR, "routingTableS": round(route_s, 2)},
           "orders": scen.orders, "disruptions": scen.disruptions, "policies": {}}
    decision_ms = {}
    for pol in (TRADITIONAL, HYPERSPEED):
        t0 = time.perf_counter()
        res = simulate(scen, pol, router, rain_router)
        decision_ms[pol] = round((time.perf_counter() - t0) * 1000 / max(1, len(scen.orders)), 2)
        res["kpis"] = kpis(scen.orders, res, cfg.riders, sum(s["pickers"] for s in scen.stores))
        res["kpis"]["msPerOrder"] = decision_ms[pol]
        res["timeline"] = timeline(scen.orders, res)
        if router.mode == "osrm":
            attach_shapes(res["legs"], rain_ok=rain_router is not None)
        out["policies"][pol] = res
    out["judgeRoutes"] = judge_routes(scen, router.mode)
    out["comparison"] = compare(out["policies"][TRADITIONAL]["kpis"], out["policies"][HYPERSPEED]["kpis"])
    return out


def _layout_json(L) -> dict:
    return {"aisles": L.aisles, "aisleGap": L.aisle_gap, "aisleLen": L.length, "pack": L.pack}


def judge_routes(scen, mode: str) -> dict:
    """Road shape from each store to the judge's door, for the store-choice map."""
    jid = scen.judge_order_id
    if not jid or mode != "osrm":
        return {}
    o = next(x for x in scen.orders if x["id"] == jid)
    out = {}
    for s in scen.stores:
        shape = _route_shape((s["lat"], s["lng"]), (o["lat"], o["lng"]))
        if shape and len(shape) >= 2:
            out[s["id"]] = [list(p) for p in shape]
    return out
